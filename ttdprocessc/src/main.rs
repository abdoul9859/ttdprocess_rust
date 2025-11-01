 
use eframe::egui;
use egui::Color32;
use egui_extras::{Column, TableBuilder};
use egui_plot::{Line, Plot, PlotPoints};
use std::sync::mpsc::{self, Receiver, Sender};
use std::thread;

mod data_loader;
use data_loader::{load_file_preview, DataFile};

mod timestamp_processor;
use timestamp_processor::{check_timestamp_pattern, TimestampValidation, CorrectionReport};

mod calculations;
use calculations::*;
 
mod ui;
use ui::theme::apply_theme;
use ui::components::{primary_button, ghost_button, card, info_banner, BannerKind, section_header};

fn main() -> Result<(), eframe::Error> {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1400.0, 900.0])
            .with_title("TTD Process - Traitement de données Time Series"),
        ..Default::default()
    };

    eframe::run_native(
        "TTD Process",
        options,
        Box::new(|cc| {
            // Apply global theme and fonts before creating the app
            apply_theme(&cc.egui_ctx);
            Ok(Box::new(TimeSeriesApp::default()))
        }),
    )
}

struct TimeSeriesApp {
    current_tab: Tab,
    current_calc_tab: CalcTab,
    file_path: String,
    preview_data: Option<DataFile>,
    header_row: usize,
    data_start_row: usize,
    imported_data: Option<ImportedData>,
    selected_columns: Vec<bool>,
    plot_settings: PlotSettings,
    selected_sheet: usize,
    preview_scroll_offset: usize,
    viz_scroll_offset: usize,
    rows_per_page: usize,
    plot_height: f32,
    show_table: bool,
    selection_mode: SelectionMode,
    x_axis_column: Option<usize>,
    y_left_columns: Vec<usize>,
    y_right_columns: Vec<usize>,
    timestamp_validation: Option<TimestampValidation>,
    correction_report: Option<CorrectionReport>,
    show_timestamp_dialog: bool,
    auto_correct_timestamps: bool,
    show_preimport_dialog: bool,
    pending_validation: Option<TimestampValidation>,
    pending_method: Option<timestamp_processor::InterpolationMethod>,

    // Résultats des calculs
    tslope_data: Option<Vec<CalculationResult>>,
    baseline_data: Option<Vec<CalculationResult>>,
    delta_t_data: Option<Vec<CalculationResult>>,
    t600_data: Option<Vec<CalculationResult>>,
    tm_data: Option<Vec<CalculationResult>>,
    stm_data: Option<Vec<CalculationResult>>,
    tmi_data: Option<Vec<CalculationResult>>,
    k_data: Option<Vec<CalculationResult>>,
    sapflow_data: Option<Vec<CalculationResult>>,

    // Paramètres de calcul
    tm_method: TmMethod,
    sapflow_alpha: f64,
    sapflow_beta: f64,

    // Sélection de données pour la visualisation (sera implémenté plus tard)
    #[allow(dead_code)]
    viz_data_types: Vec<String>,
    #[allow(dead_code)]
    viz_selected_types: Vec<bool>,

    // Suivi d'invalidation (recalcul nécessaire)
    dirty_tslope: bool,
    dirty_baseline: bool,
    dirty_delta_t: bool,
    dirty_t600: bool,
    dirty_tm: bool,
    dirty_stm: bool,
    dirty_tmi: bool,
    dirty_k: bool,
    dirty_sapflow: bool,

    // Drag droit pour mise à l'échelle personnalisée
    right_drag_start: Option<egui::Pos2>,
    right_drag_initial_bounds: Option<egui_plot::PlotBounds>,
    right_drag_target: Option<[f64; 4]>, // [x_min, x_max, y_min, y_max]

    // Tâches en arrière-plan
    task_tx: Sender<TaskMessage>,
    task_rx: Receiver<TaskMessage>,
    is_busy: bool,
    busy_label: String,

    // Orchestration des calculs en arrière-plan
    pending_calc_target: Option<CalcTab>,
    in_progress_stage: Option<CalcTab>,

    // Données environnementales optionnelles (VPD/PAR) importées séparément
    env_imported_data: Option<ImportedData>,

    // Visualisation: sélection d'affichage des résultats calculés
    viz_show_tslope: bool,
    viz_show_baseline: bool,
    viz_show_delta_t: bool,
    viz_show_t600: bool,
    viz_show_tm: bool,
    viz_show_stm: bool,
    viz_show_tmi: bool,
    viz_show_k: bool,
    viz_show_sapflow: bool,
}

#[derive(Default, PartialEq)]
enum SelectionMode {
    #[default]
    None,
    SelectingHeader,
    SelectingDataStart,
}

impl Default for TimeSeriesApp {
    fn default() -> Self {
        let (tx, rx) = mpsc::channel();
        Self {
            current_tab: Tab::default(),
            current_calc_tab: CalcTab::default(),
            file_path: String::new(),
            preview_data: None,
            header_row: 0,
            data_start_row: 1,
            imported_data: None,
            selected_columns: Vec::new(),
            plot_settings: PlotSettings::default(),
            selected_sheet: 0,
            preview_scroll_offset: 0,
            viz_scroll_offset: 0,
            rows_per_page: 100,
            plot_height: 500.0,
            show_table: true,
            selection_mode: SelectionMode::None,
            x_axis_column: None,
            y_left_columns: Vec::new(),
            y_right_columns: Vec::new(),
            timestamp_validation: None,
            correction_report: None,
            show_timestamp_dialog: false,
            auto_correct_timestamps: true,
            show_preimport_dialog: false,
            pending_validation: None,
            pending_method: None,

            // Résultats des calculs
            tslope_data: None,
            baseline_data: None,
            delta_t_data: None,
            t600_data: None,
            tm_data: None,
            stm_data: None,
            tmi_data: None,
            k_data: None,
            sapflow_data: None,

            // Paramètres de calcul
            tm_method: TmMethod::Default { nb_max_points: 1 },
            sapflow_alpha: 12.95,
            sapflow_beta: 1.0,

            // Sélection de données pour la visualisation
            viz_data_types: Vec::new(),
            viz_selected_types: Vec::new(),

            // Dirty flags
            dirty_tslope: true,
            dirty_baseline: true,
            dirty_delta_t: true,
            dirty_t600: true,
            dirty_tm: true,
            dirty_stm: true,
            dirty_tmi: true,
            dirty_k: true,
            dirty_sapflow: true,

            // État de drag droit
            right_drag_start: None,
            right_drag_initial_bounds: None,
            right_drag_target: None,

            // Background tasks
            task_tx: tx,
            task_rx: rx,
            is_busy: false,
            busy_label: String::new(),

            pending_calc_target: None,
            in_progress_stage: None,
            env_imported_data: None,

            viz_show_tslope: false,
            viz_show_baseline: false,
            viz_show_delta_t: false,
            viz_show_t600: false,
            viz_show_tm: false,
            viz_show_stm: false,
            viz_show_tmi: false,
            viz_show_k: false,
            viz_show_sapflow: false,
        }
    }

    
}

#[derive(Default, PartialEq, Clone, Copy)]
enum Tab {
    #[default]
    Import,
    Calcul,
    Visualization,
}

#[derive(Default, PartialEq, Clone, Copy)]
enum CalcTab {
    #[default]
    Tslope,
    Baseline,
    DeltaT,
    T600,
    Tm,
    Stm,
    Tmi,
    K,
    SapFlow,
}

struct PlotSettings {
    line_thickness: f32,
    show_markers: bool,
    marker_size: f32,
}

impl Default for PlotSettings {
    fn default() -> Self {
        Self {
            line_thickness: 2.0,
            show_markers: false,
            marker_size: 3.0,
        }
    }
}

struct ImportedData {
    headers: Vec<String>,
    rows: Vec<Vec<String>>,
}

// Messages échangés entre les threads de travail et l'UI
enum TaskMessage {
    PreviewLoaded(Result<DataFile, String>),
    ImportCompleted {
        imported: ImportedData,
        validation: Option<TimestampValidation>,
        report: Option<CorrectionReport>,
    },
    EnvImported(Result<ImportedData, String>),
    CalcCompleted { stage: CalcTab, data: Vec<CalculationResult> },
    Error(String),
}

impl TimeSeriesApp {
    // Ordre des dépendances
    fn calc_order() -> [CalcTab; 9] {
        [
            CalcTab::Tslope,
            CalcTab::Baseline,
            CalcTab::DeltaT,
            CalcTab::T600,
            CalcTab::Tm,
            CalcTab::Stm,
            CalcTab::Tmi,
            CalcTab::K,
            CalcTab::SapFlow,
        ]
    }

    fn invalidate_from(&mut self, stage: CalcTab) {
        for s in Self::calc_order() {
            // Marquer à partir de 'stage'
            let mark = match (s, stage) {
                (a, b) if Self::index_of(a) >= Self::index_of(b) => true,
                _ => false,
            };
            if mark { self.set_dirty(s, true); }
        }
    }

    fn index_of(s: CalcTab) -> usize {
        match s {
            CalcTab::Tslope => 0,
            CalcTab::Baseline => 1,
            CalcTab::DeltaT => 2,
            CalcTab::T600 => 3,
            CalcTab::Tm => 4,
            CalcTab::Stm => 5,
            CalcTab::Tmi => 6,
            CalcTab::K => 7,
            CalcTab::SapFlow => 8,
        }
    }

    fn set_dirty(&mut self, s: CalcTab, v: bool) {
        match s {
            CalcTab::Tslope => self.dirty_tslope = v,
            CalcTab::Baseline => self.dirty_baseline = v,
            CalcTab::DeltaT => self.dirty_delta_t = v,
            CalcTab::T600 => self.dirty_t600 = v,
            CalcTab::Tm => self.dirty_tm = v,
            CalcTab::Stm => self.dirty_stm = v,
            CalcTab::Tmi => self.dirty_tmi = v,
            CalcTab::K => self.dirty_k = v,
            CalcTab::SapFlow => self.dirty_sapflow = v,
        }
    }

    fn is_dirty(&self, s: CalcTab) -> bool {
        match s {
            CalcTab::Tslope => self.dirty_tslope,
            CalcTab::Baseline => self.dirty_baseline,
            CalcTab::DeltaT => self.dirty_delta_t,
            CalcTab::T600 => self.dirty_t600,
            CalcTab::Tm => self.dirty_tm,
            CalcTab::Stm => self.dirty_stm,
            CalcTab::Tmi => self.dirty_tmi,
            CalcTab::K => self.dirty_k,
            CalcTab::SapFlow => self.dirty_sapflow,
        }
    }

    // Assure le calcul jusqu'à 'stage' (calc la chaîne de dépendances si nécessaire)
    fn ensure_calc(&mut self, stage: CalcTab) {
        // Pré-requis importés
        if self.imported_data.is_none() { return; }

        // Calcul récursif des dépendances précédentes
        let idx = Self::index_of(stage);
        for s in Self::calc_order().iter().take(idx) {
            self.ensure_one(*s);
        }
        // Calcul du stage demandé
        self.ensure_one(stage);
    }

    fn has_result(&self, stage: CalcTab) -> bool {
        match stage {
            CalcTab::Tslope => self.tslope_data.is_some(),
            CalcTab::Baseline => self.baseline_data.is_some(),
            CalcTab::DeltaT => self.delta_t_data.is_some(),
            CalcTab::T600 => self.t600_data.is_some(),
            CalcTab::Tm => self.tm_data.is_some(),
            CalcTab::Stm => self.stm_data.is_some(),
            CalcTab::Tmi => self.tmi_data.is_some(),
            CalcTab::K => self.k_data.is_some(),
            CalcTab::SapFlow => self.sapflow_data.is_some(),
        }
    }

    fn ensure_one(&mut self, stage: CalcTab) {
        // Compute if marked dirty OR missing result
        if !self.is_dirty(stage) && self.has_result(stage) { return; }
        match stage {
            CalcTab::Tslope => self.perform_tslope_calculation(),
            CalcTab::Baseline => self.perform_baseline_calculation(),
            CalcTab::DeltaT => self.perform_delta_t_calculation(),
            CalcTab::T600 => self.perform_t600_calculation(),
            CalcTab::Tm => self.perform_tm_calculation(),
            CalcTab::Stm => self.perform_stm_calculation(),
            CalcTab::Tmi => self.perform_tmi_calculation(),
            CalcTab::K => self.perform_k_calculation(),
            CalcTab::SapFlow => self.perform_sapflow_calculation(),
        }
        self.set_dirty(stage, false);
    }

    // ---------- CSV helpers (export/import for calculation results) ----------
    fn collect_columns(data: &[CalculationResult]) -> Vec<String> {
        use std::collections::BTreeSet;
        let mut set = BTreeSet::new();
        for r in data { for k in r.values.keys() { set.insert(k.clone()); } }
        set.into_iter().collect()
    }

    fn export_results_csv(&self, title: &str, data: &[CalculationResult]) {
        if data.is_empty() { return; }
        if let Some(path) = rfd::FileDialog::new().set_file_name(format!("{}-export.csv", title)).save_file() {
            let cols = Self::collect_columns(data);
            if let Ok(mut f) = std::fs::File::create(path) {
                // Header
                let mut header = String::from("timestamp");
                for c in &cols { header.push(','); header.push_str(c); }
                header.push('\n');
                let _ = std::io::Write::write_all(&mut f, header.as_bytes());
                // Rows
                for r in data {
                    let ts = r.timestamp.format("%Y-%m-%d %H:%M:%S").to_string();
                    let mut line = ts;
                    for c in &cols {
                        line.push(',');
                        if let Some(v) = r.values.get(c) { line.push_str(&format!("{}", v)); }
                    }
                    line.push('\n');
                    let _ = std::io::Write::write_all(&mut f, line.as_bytes());
                }
            }
        }
    }

    fn import_results_csv(&self) -> Option<Vec<CalculationResult>> {
        let file = rfd::FileDialog::new().add_filter("CSV", &["csv"]).pick_file()?;
        let fh = std::fs::File::open(file).ok()?;
        let mut reader = std::io::BufReader::new(fh);
        let mut first_line = String::new();
        if std::io::BufRead::read_line(&mut reader, &mut first_line).ok()? == 0 { return None; }
        let header: Vec<String> = first_line.trim_end().split(',').map(|s| s.to_string()).collect();
        if header.is_empty() || header[0].to_lowercase() != "timestamp" { return None; }
        let cols = header[1..].to_vec();
        let mut results: Vec<CalculationResult> = Vec::new();
        for line in std::io::BufRead::lines(&mut reader).flatten() {
            let parts: Vec<&str> = line.split(',').collect();
            if parts.is_empty() { continue; }
            if let Ok(ndt) = chrono::NaiveDateTime::parse_from_str(parts[0].trim(), "%Y-%m-%d %H:%M:%S") {
                let ts = chrono::DateTime::<chrono::Utc>::from_naive_utc_and_offset(ndt, chrono::Utc);
                let mut values = std::collections::HashMap::new();
                for (i, col) in cols.iter().enumerate() {
                    let idx = i + 1;
                    if let Some(raw) = parts.get(idx) {
                        let norm = raw.trim().replace(',', ".");
                        if let Ok(v) = norm.parse::<f64>() { values.insert(col.clone(), v); }
                    }
                }
                results.push(CalculationResult { timestamp: ts, values });
            }
        }
        Some(results)
    }

    fn assign_imported_stage(&mut self, stage: CalcTab, data: Vec<CalculationResult>) {
        match stage {
            CalcTab::Tslope => { self.tslope_data = Some(data); },
            CalcTab::Baseline => { self.baseline_data = Some(data); },
            CalcTab::DeltaT => { self.delta_t_data = Some(data); },
            CalcTab::T600 => { self.t600_data = Some(data); },
            CalcTab::Tm => { self.tm_data = Some(data); },
            CalcTab::Stm => { self.stm_data = Some(data); },
            CalcTab::Tmi => { self.tmi_data = Some(data); },
            CalcTab::K => { self.k_data = Some(data); },
            CalcTab::SapFlow => { self.sapflow_data = Some(data); },
        }
        // Clear dirty for this stage and mark downstream as dirty
        self.set_dirty(stage, false);
        let idx = Self::index_of(stage);
        for s in Self::calc_order().iter().skip(idx + 1) { self.set_dirty(*s, true); }
    }

    fn render_import_tab(&mut self, ui: &mut egui::Ui) {
        egui::ScrollArea::vertical().show(ui, |ui| {
            section_header(ui, "Importation de données", Some("Chargez un fichier CSV/XLSX et configurez les lignes d'en-tête"));
            ui.add_space(6.0);

            // Sélection de fichier
            card(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.label("Chemin:");
                    let w = ui.available_width() - 220.0;
                    ui.add_sized([w, 28.0], egui::TextEdit::singleline(&mut self.file_path));
                    if primary_button(ui, "📁 Parcourir").clicked() {
                        if let Some(path) = rfd::FileDialog::new().add_filter("Fichiers", &["csv", "xlsx", "xls"]).pick_file() {
                            self.file_path = path.display().to_string();
                            self.load_preview();
                        }
                    }
                    if ghost_button(ui, "🔄 Charger").clicked() { self.load_preview(); }
                });
            });

            ui.add_space(8.0);

            // Aperçu minimal
            if let Some(data) = &self.preview_data {
                card(ui, |ui| {
                    ui.horizontal(|ui| {
                        ui.label(egui::RichText::new("Prévisualisation").size(12.0).strong());
                        ui.label(egui::RichText::new(format!("({} lignes)", data.rows.len())).size(10.0).color(egui::Color32::from_rgb(125, 135, 156)));
                    });
                    ui.add_space(6.0);
                    egui::ScrollArea::horizontal().max_height(280.0).show(ui, |ui| {
                        TableBuilder::new(ui)
                            .striped(true)
                            .cell_layout(egui::Layout::left_to_right(egui::Align::Center))
                            .min_scrolled_height(0.0)
                            .columns(Column::initial(100.0), data.columns)
                            .header(22.0, |mut header| {
                                for i in 0..data.columns { header.col(|ui| { ui.label(format!("Col {}", i+1)); }); }
                            })
                            .body(|mut body| {
                                for row in data.rows.iter().take(40) {
                                    body.row(20.0, |mut row_ui| { for cell in row { row_ui.col(|ui| { ui.label(cell); }); } });
                                }
                            });
                    });
                });
            }

            ui.add_space(10.0);
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if primary_button(ui, "✅ Importer les données").clicked() { self.check_and_import_data(); }
            });
        });
    }

    fn render_visualization_tab(&mut self, ui: &mut egui::Ui) {
        egui::ScrollArea::vertical().show(ui, |ui| {
            section_header(ui, "Visualisation des données", Some("Visualisez vos données et résultats de calculs"));
            ui.add_space(10.0);

            if let Some(data) = &self.imported_data {
                // Sélecteurs pour afficher les résultats calculés
                card(ui, |ui| {
                    ui.label(egui::RichText::new("📊 Résultats à afficher").size(12.0).strong());
                    ui.add_space(6.0);
                    
                    ui.horizontal_wrapped(|ui| {
                        ui.checkbox(&mut self.viz_show_tslope, "Tslope");
                        ui.checkbox(&mut self.viz_show_baseline, "Baseline");
                        ui.checkbox(&mut self.viz_show_delta_t, "Delta T");
                        ui.checkbox(&mut self.viz_show_t600, "T600");
                        ui.checkbox(&mut self.viz_show_tm, "Tm");
                        ui.checkbox(&mut self.viz_show_stm, "sTm");
                        ui.checkbox(&mut self.viz_show_tmi, "Tmi");
                        ui.checkbox(&mut self.viz_show_k, "K");
                        ui.checkbox(&mut self.viz_show_sapflow, "Flux de sève");
                    });
                });

                ui.add_space(10.0);

                // Afficher les graphiques des résultats sélectionnés
                if self.viz_show_tslope {
                    if let Some(d) = &self.tslope_data {
                        self.render_calc_plot(ui, d, "Tslope");
                    }
                }
                if self.viz_show_baseline {
                    if let Some(d) = &self.baseline_data {
                        self.render_calc_plot(ui, d, "Baseline");
                    }
                }
                if self.viz_show_delta_t {
                    if let Some(d) = &self.delta_t_data {
                        self.render_calc_plot(ui, d, "Delta T");
                    }
                }
                if self.viz_show_t600 {
                    if let Some(d) = &self.t600_data {
                        self.render_calc_plot(ui, d, "T600");
                    }
                }
                if self.viz_show_tm {
                    if let Some(d) = &self.tm_data {
                        self.render_calc_plot(ui, d, "Tm");
                    }
                }
                if self.viz_show_stm {
                    if let Some(d) = &self.stm_data {
                        self.render_calc_plot(ui, d, "sTm");
                    }
                }
                if self.viz_show_tmi {
                    if let Some(d) = &self.tmi_data {
                        self.render_calc_plot(ui, d, "Tmi");
                    }
                }
                if self.viz_show_k {
                    if let Some(d) = &self.k_data {
                        self.render_calc_plot(ui, d, "K");
                    }
                }
                if self.viz_show_sapflow {
                    if let Some(d) = &self.sapflow_data {
                        self.render_calc_plot(ui, d, "Flux de sève");
                    }
                }

                ui.add_space(15.0);
                ui.separator();
                ui.add_space(10.0);

                // Tableau des données brutes
                ui.heading("Données brutes");
                ui.add_space(10.0);

                card(ui, |ui| {
                    ui.horizontal(|ui| {
                        ui.checkbox(&mut self.show_table, "");
                        ui.label(egui::RichText::new("📋 Tableau de données").size(12.0).strong());
                        ui.label(egui::RichText::new(format!("({} lignes)", data.rows.len())).size(10.0).color(egui::Color32::from_rgb(125, 135, 156)));
                    });
                    
                    if self.show_table {
                        ui.add_space(10.0);

                        let max_offset = data.rows.len().saturating_sub(self.rows_per_page);
                        ui.horizontal(|ui| {
                            if ghost_button(ui, "⬅️ Précédent").clicked() && self.viz_scroll_offset > 0 {
                                self.viz_scroll_offset = self.viz_scroll_offset.saturating_sub(self.rows_per_page);
                            }

                            ui.label(egui::RichText::new(format!("Lignes {} à {}",
                                self.viz_scroll_offset + 1,
                                (self.viz_scroll_offset + self.rows_per_page).min(data.rows.len())
                            )).strong());

                            if ghost_button(ui, "Suivant ➡️").clicked() && self.viz_scroll_offset < max_offset {
                                self.viz_scroll_offset = (self.viz_scroll_offset + self.rows_per_page).min(max_offset);
                            }
                            
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                ui.add(egui::DragValue::new(&mut self.rows_per_page).range(10..=500).prefix("Lignes/page: "));
                            });
                        });

                        ui.add_space(8.0);

                        let end_row = (self.viz_scroll_offset + self.rows_per_page).min(data.rows.len());
                        let visible_rows = &data.rows[self.viz_scroll_offset..end_row];

                        egui::ScrollArea::horizontal()
                            .max_height(350.0)
                            .show(ui, |ui| {
                                TableBuilder::new(ui)
                                    .striped(true)
                                    .cell_layout(egui::Layout::left_to_right(egui::Align::Center))
                                    .min_scrolled_height(0.0)
                                    .columns(Column::initial(110.0).at_least(80.0).resizable(true), data.headers.len())
                                    .header(24.0, |mut header| {
                                        for col_name in &data.headers {
                                            header.col(|ui| {
                                                ui.strong(egui::RichText::new(col_name).size(11.0));
                                            });
                                        }
                                    })
                                    .body(|mut body| {
                                        for row in visible_rows {
                                            body.row(22.0, |mut row_ui| {
                                                for cell in row {
                                                    row_ui.col(|ui| {
                                                        ui.label(egui::RichText::new(cell).size(11.0));
                                                    });
                                                }
                                            });
                                        }
                                    });
                            });
                    }
                });
            } else {
                ui.centered_and_justified(|ui| {
                    ui.label("Aucune donnée importée. Veuillez importer des données depuis l'onglet Importation.");
                });
            }
        });
    }

    fn load_preview(&mut self) {
        let path = self.file_path.clone();
        let sheet = self.selected_sheet;
        let tx = self.task_tx.clone();
        self.is_busy = true;
        self.busy_label = "Chargement de l'aperçu...".to_string();
        thread::spawn(move || {
            let result = load_file_preview(&path, Some(sheet))
                .map_err(|e| e.to_string());
            let _ = tx.send(TaskMessage::PreviewLoaded(result));
        });
    }

    fn check_and_import_data(&mut self) {
        if let Some(preview) = &self.preview_data {
            if self.header_row < preview.rows.len() && self.data_start_row < preview.rows.len() {
                let headers = preview.rows[self.header_row].clone();
                let data_rows = &preview.rows[self.data_start_row..];

                // Chercher la colonne TIMESTAMP
                let timestamp_col_idx = headers.iter().position(|h|
                    h.to_uppercase().contains("TIMESTAMP") ||
                    h.to_uppercase().contains("TIME") ||
                    h.to_uppercase().contains("DATE")
                );

                if let Some(ts_idx) = timestamp_col_idx {
                    let timestamps: Vec<String> = data_rows.iter()
                        .map(|row| row.get(ts_idx).unwrap_or(&String::new()).clone())
                        .collect();

                    let validation = check_timestamp_pattern(&timestamps);

                    if !validation.is_valid && !validation.anomalies.is_empty() {
                        // Déterminer la méthode qui sera utilisée
                        let total_gaps = validation.anomalies.len();
                        let method = if total_gaps > timestamp_processor::LARGE_GAP_THRESHOLD {
                            timestamp_processor::InterpolationMethod::PatternBased
                        } else {
                            timestamp_processor::InterpolationMethod::Linear
                        };

                        self.pending_validation = Some(validation);
                        self.pending_method = Some(method);
                        self.show_preimport_dialog = true;
                        return;
                    }
                }

                // Pas de problème détecté, importer directement
                self.import_data();
            }
        }
    }

    fn render_preimport_dialog(&mut self, ctx: &egui::Context) {
        let mut close_dialog = false;
        let mut confirm_import = false;

        egui::Window::new("⚠️ Problèmes de Timestamps Détectés")
            .open(&mut self.show_preimport_dialog)
            .fixed_size([600.0, 400.0])
            .collapsible(false)
            .show(ctx, |ui| {
                if let Some(validation) = &self.pending_validation {
                    ui.heading("Anomalies détectées dans les données");
                    ui.add_space(10.0);

                    egui::Frame::none()
                        .fill(egui::Color32::from_rgba_unmultiplied(99, 102, 241, 20))
                        .stroke(egui::Stroke::new(1.5, egui::Color32::from_rgba_unmultiplied(99, 102, 241, 100)))
                        .rounding(egui::Rounding::same(10.0))
                        .inner_margin(egui::Margin::same(14.0))
                        .show(ui, |ui| {
                            ui.label(egui::RichText::new("📊 Statistiques")
                                .size(16.0)
                                .color(egui::Color32::from_rgb(147, 197, 253))
                                .strong());
                            ui.add_space(5.0);

                            ui.horizontal(|ui| {
                                ui.label("Total de timestamps vérifiés:");
                                ui.label(egui::RichText::new(validation.total_checked.to_string())
                                    .strong());
                            });

                            ui.horizontal(|ui| {
                                ui.label("Anomalies trouvées:");
                                ui.label(egui::RichText::new(validation.anomalies.len().to_string())
                                    .color(egui::Color32::from_rgb(255, 100, 100))
                                    .strong());
                            });
                        });

                    ui.add_space(15.0);

                    if let Some(method) = &self.pending_method {
                        let (method_name, method_color, method_icon, method_desc) = match method {
                            timestamp_processor::InterpolationMethod::Linear => (
                                "Interpolation Linéaire",
                                egui::Color32::from_rgb(100, 200, 255),
                                "📏",
                                "Les valeurs manquantes seront calculées par interpolation linéaire simple.\nRecommandé pour les petits gaps de données."
                            ),
                            timestamp_processor::InterpolationMethod::PatternBased => (
                                "Prédiction Basée sur Patterns (IA)",
                                egui::Color32::from_rgb(255, 150, 255),
                                "🧠",
                                "Les valeurs manquantes seront prédites en analysant :\n• Les tendances dans les données\n• Les cycles et patterns répétitifs\n• L'historique avant et après le gap\n\nRecommandé pour les grands gaps (>20 points)."
                            ),
                            timestamp_processor::InterpolationMethod::Hybrid => (
                                "Méthode Hybride",
                                egui::Color32::from_rgb(255, 255, 100),
                                "⚡",
                                "Combinaison intelligente des deux méthodes selon le contexte."
                            ),
                        };

                        egui::Frame::none()
                            .fill(egui::Color32::from_rgb(24, 27, 36))
                            .stroke(egui::Stroke::new(1.5, egui::Color32::from_rgba_unmultiplied(99, 102, 241, 100)))
                            .rounding(egui::Rounding::same(10.0))
                            .inner_margin(egui::Margin::same(14.0))
                            .show(ui, |ui| {
                                ui.label(egui::RichText::new("🔧 Méthode de Correction")
                                    .size(16.0)
                                    .color(egui::Color32::from_rgb(147, 197, 253))
                                    .strong());
                                ui.add_space(5.0);

                                ui.horizontal(|ui| {
                                    ui.label(egui::RichText::new(method_icon).size(20.0));
                                    ui.label(egui::RichText::new(method_name)
                                        .size(14.0)
                                        .color(method_color)
                                        .strong());
                                });

                                ui.add_space(5.0);
                                ui.label(egui::RichText::new(method_desc)
                                    .color(egui::Color32::LIGHT_GRAY)
                                    .size(12.0));
                            });
                    }

                    ui.add_space(20.0);

                    ui.label(egui::RichText::new("⚠️ Le chargement des données nécessitera une correction automatique.")
                        .color(egui::Color32::from_rgb(255, 200, 100))
                        .size(13.0));

                    ui.add_space(15.0);
                    ui.separator();
                    ui.add_space(10.0);

                    ui.horizontal(|ui| {
                        if ui.button("❌ Annuler").clicked() {
                            close_dialog = true;
                        }

                        ui.add_space(10.0);

                        if ui.button("✅ Importer avec Correction").clicked() {
                            confirm_import = true;
                        }
                    });
                }
            });

        if close_dialog {
            self.show_preimport_dialog = false;
            self.pending_validation = None;
            self.pending_method = None;
        }

        if confirm_import {
            self.show_preimport_dialog = false;
            self.auto_correct_timestamps = true;  // Activer la correction
            self.import_data();
        }
    }

    fn import_data(&mut self) {
        if let Some(preview) = &self.preview_data {
            if self.header_row < preview.rows.len() && self.data_start_row < preview.rows.len() {
                let headers = preview.rows[self.header_row].clone();
                let data_rows = preview.rows[self.data_start_row..].to_vec();
                let auto_correct = self.auto_correct_timestamps;
                let tx = self.task_tx.clone();

                self.is_busy = true;
                self.busy_label = "Importation en cours...".to_string();

                thread::spawn(move || {
                    // Chercher la colonne TIMESTAMP
                    let timestamp_col_idx = headers.iter().position(|h|
                        h.to_uppercase().contains("TIMESTAMP") ||
                        h.to_uppercase().contains("TIME") ||
                        h.to_uppercase().contains("DATE")
                    );

                    let mut validation_opt: Option<TimestampValidation> = None;
                    let mut report_opt: Option<CorrectionReport> = None;

                    if let Some(ts_idx) = timestamp_col_idx {
                        let timestamps: Vec<String> = data_rows.iter()
                            .map(|row| row.get(ts_idx).unwrap_or(&String::new()).clone())
                            .collect();

                        let validation = check_timestamp_pattern(&timestamps);
                        if !validation.is_valid {
                            validation_opt = Some(validation.clone());

                            if auto_correct && !validation.anomalies.is_empty() {
                                let total_before = data_rows.len();
                                let timestamps_added = validation.anomalies.len();
                                let values_interpolated = timestamps_added * (headers.len() - 1);

                                let method_used = if timestamps_added > timestamp_processor::LARGE_GAP_THRESHOLD {
                                    timestamp_processor::InterpolationMethod::PatternBased
                                } else {
                                    timestamp_processor::InterpolationMethod::Linear
                                };

                                report_opt = Some(CorrectionReport {
                                    timestamps_added,
                                    values_interpolated,
                                    total_rows_before: total_before,
                                    total_rows_after: total_before + timestamps_added,
                                    percentage_corrected: timestamp_processor::calculate_correction_percentage(
                                        total_before,
                                        timestamps_added
                                    ),
                                    gaps_info: vec![],
                                    method_used,
                                });
                            }
                        }
                    }

                    let imported = ImportedData { headers, rows: data_rows };
                    let _ = tx.send(TaskMessage::ImportCompleted { imported, validation: validation_opt, report: report_opt });
                });
            }
        }
    }

    fn import_env_vpd_par(&mut self) {
        if let Some(path) = rfd::FileDialog::new().add_filter("Données", &["csv", "xlsx", "xls"]).pick_file() {
            let path_str = path.to_string_lossy().to_string();
            let tx = self.task_tx.clone();
            self.is_busy = true;
            self.busy_label = "Import VPD/PAR...".to_string();
            thread::spawn(move || {
                let res: Result<ImportedData, String> = load_file_preview(&path_str, None)
                    .map_err(|e| e.to_string())
                    .and_then(|df| {
                        if df.rows.is_empty() { return Err("Fichier vide".to_string()); }
                        let headers = df.rows[0].clone();
                        let rows = if df.rows.len() > 1 { df.rows[1..].to_vec() } else { vec![] };
                        Ok(ImportedData { headers, rows })
                    });
                let _ = tx.send(TaskMessage::EnvImported(res));
            });
        }
    }

    // Démarre une chaîne de calculs jusqu'à l'étape cible en arrière-plan
    fn start_calc(&mut self, target: CalcTab) {
        self.pending_calc_target = Some(target);
        self.schedule_next_calc();
    }

    // Planifie la prochaine étape à calculer si les prérequis sont prêts
    fn schedule_next_calc(&mut self) {
        if self.in_progress_stage.is_some() { return; }
        let Some(target) = self.pending_calc_target else { return; };

        for stage in Self::calc_order().iter().copied() {
            if Self::index_of(stage) > Self::index_of(target) { break; }
            let missing = !self.has_result(stage) || self.is_dirty(stage);
            if missing && self.prereqs_ready(stage) {
                self.spawn_calculation(stage);
                return;
            }
        }

        // Plus rien à faire
        self.pending_calc_target = None;
        self.in_progress_stage = None;
        self.is_busy = false;
        self.busy_label.clear();
    }

    // Vérifie que toutes les étapes précédentes ont des résultats
    fn prereqs_ready(&self, stage: CalcTab) -> bool {
        let idx = Self::index_of(stage);
        for s in Self::calc_order().iter().take(idx) {
            if !self.has_result(*s) { return false; }
        }
        true
    }

    // Lance un thread pour calculer une étape précise et envoie le résultat via le channel
    fn spawn_calculation(&mut self, stage: CalcTab) {
        self.in_progress_stage = Some(stage);
        self.is_busy = true;
        self.busy_label = match stage {
            CalcTab::Tslope => "Calcul Tslope...".into(),
            CalcTab::Baseline => "Calcul Baseline...".into(),
            CalcTab::DeltaT => "Calcul Delta T...".into(),
            CalcTab::T600 => "Création T600...".into(),
            CalcTab::Tm => "Calcul Tm...".into(),
            CalcTab::Stm => "Calcul sTm...".into(),
            CalcTab::Tmi => "Calcul Tmi...".into(),
            CalcTab::K => "Calcul K...".into(),
            CalcTab::SapFlow => "Calcul Flux de Sève...".into(),
        };

        let tx = self.task_tx.clone();

        match stage {
            CalcTab::Tslope => {
                if let Some(imported) = &self.imported_data {
                    let data_points = self.convert_to_datapoints(imported);
                    thread::spawn(move || {
                        let res = calculate_tslope(&data_points);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::Tslope, data: res });
                    });
                }
            }
            CalcTab::Baseline => {
                if let (Some(imported), Some(tslope)) = (&self.imported_data, &self.tslope_data) {
                    let data_points = self.convert_to_datapoints(imported);
                    let ts = tslope.clone();
                    thread::spawn(move || {
                        let res = calculate_baseline(&data_points, &ts, &TIMESTAMP_PATTERN);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::Baseline, data: res });
                    });
                }
            }
            CalcTab::DeltaT => {
                if let (Some(imported), Some(baseline)) = (&self.imported_data, &self.baseline_data) {
                    let data_points = self.convert_to_datapoints(imported);
                    let bl = baseline.clone();
                    thread::spawn(move || {
                        let res = calculate_delta_t(&data_points, &bl);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::DeltaT, data: res });
                    });
                }
            }
            CalcTab::T600 => {
                if let Some(delta_t) = &self.delta_t_data {
                    let dt = delta_t.clone();
                    thread::spawn(move || {
                        let res = create_t600_dataframe(&dt);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::T600, data: res });
                    });
                }
            }
            CalcTab::Tm => {
                if let Some(t600) = &self.t600_data {
                    let d = t600.clone();
                    let raw_src = self.env_imported_data.as_ref().or(self.imported_data.as_ref());
                    let raw = raw_src.map(|imp| self.convert_to_datapoints(imp)).unwrap_or_default();
                    let method = self.tm_method;
                    thread::spawn(move || {
                        let res = match method {
                            TmMethod::VpdPar { vpd_threshold, par_threshold } => {
                                calculate_tm_vpd_par(&d, &raw, vpd_threshold, par_threshold)
                            }
                            _ => calculate_tm(&d, method),
                        };
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::Tm, data: res });
                    });
                }
            }
            CalcTab::Stm => {
                if let Some(tm) = &self.tm_data {
                    let d = tm.clone();
                    thread::spawn(move || {
                        let res = calculate_stm(&d);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::Stm, data: res });
                    });
                }
            }
            CalcTab::Tmi => {
                if let (Some(tm), Some(stm)) = (&self.tm_data, &self.stm_data) {
                    let tma = tm.clone();
                    let stma = stm.clone();
                    thread::spawn(move || {
                        let res = calculate_tmi(&tma, &stma);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::Tmi, data: res });
                    });
                }
            }
            CalcTab::K => {
                if let (Some(tmi), Some(t600)) = (&self.tmi_data, &self.t600_data) {
                    let a = tmi.clone();
                    let b = t600.clone();
                    thread::spawn(move || {
                        let res = calculate_k(&a, &b);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::K, data: res });
                    });
                }
            }
            CalcTab::SapFlow => {
                if let Some(k) = &self.k_data {
                    let d = k.clone();
                    let alpha = self.sapflow_alpha;
                    let beta = self.sapflow_beta;
                    thread::spawn(move || {
                        let res = calculate_sapflow(&d, alpha, beta);
                        let _ = tx.send(TaskMessage::CalcCompleted { stage: CalcTab::SapFlow, data: res });
                    });
                }
            }
        }
    }

    fn render_tslope_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de Tslope", Some("Calcul de la pente de température"));
        ui.add_space(4.0);

        if self.imported_data.is_none() {
            info_banner(ui, BannerKind::Warning, "Données requises", "Veuillez d'abord importer des données depuis l'onglet Import");
            return;
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer Tslope").clicked() { 
                    self.start_calc(CalcTab::Tslope); 
                }
                
                if let Some(data) = &self.tslope_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("Tslope", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::Tslope, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(tslope_data) = &self.tslope_data {
            self.render_calc_plot(ui, tslope_data, "Tslope");
            self.render_calculation_results(ui, tslope_data, "Tslope");
        }
    }

    fn render_baseline_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de Baseline", Some("Ligne de base des températures"));
        ui.add_space(4.0);

        if self.tslope_data.is_none() {
            info_banner(ui, BannerKind::Warning, "Pré-requis manquant", "Veuillez d'abord calculer Tslope");
            return;
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer Baseline").clicked() { 
                    self.start_calc(CalcTab::Baseline); 
                }
                
                if let Some(data) = &self.baseline_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("Baseline", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::Baseline, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(baseline_data) = &self.baseline_data {
            self.render_calc_plot(ui, baseline_data, "Baseline");
            self.render_calculation_results(ui, baseline_data, "Baseline");
        }
    }

    fn render_delta_t_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de Delta T", Some("Différence de température"));
        ui.add_space(4.0);

        if self.baseline_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "Baseline manquante: le calcul enchaînera automatiquement.");
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer Delta T").clicked() { 
                    self.start_calc(CalcTab::DeltaT); 
                }
                
                if let Some(data) = &self.delta_t_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("DeltaT", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::DeltaT, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(delta_t_data) = &self.delta_t_data {
            self.render_calc_plot(ui, delta_t_data, "Delta T");
            self.render_calculation_results(ui, delta_t_data, "Delta T");
        }
    }

    fn render_t600_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de T600", Some("Température à 600s"));
        ui.add_space(4.0);

        if self.delta_t_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "Delta T manquant: le calcul enchaînera automatiquement.");
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer T600").clicked() { 
                    self.start_calc(CalcTab::T600); 
                }
                
                if let Some(data) = &self.t600_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("T600", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::T600, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(t600_data) = &self.t600_data {
            self.render_calc_plot(ui, t600_data, "T600");
            self.render_calculation_results(ui, t600_data, "T600");
        }
    }

    fn render_tm_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de Tm", Some("Température maximale"));
        ui.add_space(4.0);

        if self.t600_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "T600 manquant: le calcul enchaînera automatiquement.");
        }

        // Configuration de la méthode
        card(ui, |ui| {
            ui.label(egui::RichText::new("Configuration").size(12.0).strong());
            ui.add_space(6.0);
            
            ui.horizontal(|ui| {
                ui.label("Méthode:");
                egui::ComboBox::from_id_salt("tm_method")
                    .width(180.0)
                    .selected_text(match self.tm_method {
                        TmMethod::Default { .. } => "Défaut (Max entre 20h-8h)",
                        TmMethod::MovingWindow { .. } => "Fenêtre glissante",
                        TmMethod::Predawn { .. } => "Pré-aube",
                        TmMethod::DoubleRegression { .. } => "Double régression",
                        TmMethod::VpdPar { .. } => "VPD/PAR",
                    })
                    .show_ui(ui, |ui| {
                        let before = self.tm_method;
                        let mut changed = false;
                        changed |= ui.selectable_value(&mut self.tm_method, TmMethod::Default { nb_max_points: 1 }, "Défaut").changed();
                        changed |= ui.selectable_value(&mut self.tm_method, TmMethod::MovingWindow { window_hours: 12 }, "Fenêtre glissante").changed();
                        changed |= ui.selectable_value(&mut self.tm_method, TmMethod::Predawn { start_hour: 3, end_hour: 5 }, "Pré-aube").changed();
                        changed |= ui.selectable_value(&mut self.tm_method, TmMethod::DoubleRegression { min_points: 7 }, "Double régression").changed();
                        changed |= ui.selectable_value(&mut self.tm_method, TmMethod::VpdPar { vpd_threshold: 2.0, par_threshold: 50.0 }, "VPD/PAR").changed();
                        if changed && self.tm_method != before { self.invalidate_from(CalcTab::Tm); }
                    });
            });

            ui.add_space(6.0);

            // Paramètres selon la méthode
            let mut tm_params_changed = false;
            match &mut self.tm_method {
                TmMethod::Default { nb_max_points } => {
                    ui.horizontal(|ui| {
                        ui.label("Nombre de points max:");
                        if ui.add(egui::DragValue::new(nb_max_points).range(1..=5)).changed() { tm_params_changed = true; }
                    });
                }
                TmMethod::MovingWindow { window_hours } => {
                    ui.horizontal(|ui| {
                        ui.label("Taille fenêtre (heures):");
                        if ui.add(egui::DragValue::new(window_hours).range(1..=24)).changed() { tm_params_changed = true; }
                    });
                }
                TmMethod::Predawn { start_hour, end_hour } => {
                    ui.horizontal(|ui| {
                        ui.label("Heure début:");
                        if ui.add(egui::DragValue::new(start_hour).range(0..=23)).changed() { tm_params_changed = true; }
                        ui.label("Heure fin:");
                        if ui.add(egui::DragValue::new(end_hour).range(0..=23)).changed() { tm_params_changed = true; }
                    });
                }
                TmMethod::DoubleRegression { min_points } => {
                    ui.horizontal(|ui| {
                        ui.label("Points minimum:");
                        if ui.add(egui::DragValue::new(min_points).range(3..=15)).changed() { tm_params_changed = true; }
                    });
                }
                TmMethod::VpdPar { vpd_threshold, par_threshold } => {
                    ui.horizontal(|ui| {
                        ui.label("Seuil VPD (kPa):");
                        if ui.add(egui::DragValue::new(vpd_threshold).range(0.0..=5.0).speed(0.05)).changed() { tm_params_changed = true; }
                        ui.label("Seuil PAR (µmol m⁻² s⁻¹):");
                        if ui.add(egui::DragValue::new(par_threshold).range(0.0..=2500.0).speed(10.0)).changed() { tm_params_changed = true; }
                    });
                }
            }
            if tm_params_changed { self.invalidate_from(CalcTab::Tm); }
        });

        ui.add_space(10.0);

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer Tm").clicked() { 
                    self.start_calc(CalcTab::Tm); 
                }
                
                if let Some(data) = &self.tm_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("Tm", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::Tm, data); 
                    }
                }

                if ghost_button(ui, "🌤️ Importer VPD/PAR").clicked() {
                    self.import_env_vpd_par();
                }
            });
        });

        if let Some(env) = &self.env_imported_data {
            let cols = env.headers.len();
            ui.label(format!("Données VPD/PAR importées ({} colonnes)", cols));
        }

        ui.add_space(15.0);

        if let Some(tm_data) = &self.tm_data {
            self.render_calc_plot(ui, tm_data, "Tm");
            self.render_calculation_results(ui, tm_data, "Tm");
        }
    }

    fn render_stm_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de sTm", Some("Écart-type de Tm"));
        ui.add_space(4.0);

        if self.tm_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "Tm manquant: le calcul enchaînera automatiquement.");
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer sTm").clicked() { 
                    self.start_calc(CalcTab::Stm); 
                }
                
                if let Some(data) = &self.stm_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("sTm", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::Stm, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(stm_data) = &self.stm_data {
            self.render_calc_plot(ui, stm_data, "sTm");
            self.render_calculation_results(ui, stm_data, "sTm");
        }
    }

    fn render_tmi_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de Tmi", Some("Tm inférieur"));
        ui.add_space(4.0);

        if self.tm_data.is_none() || self.stm_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "Tm/sTm manquants: le calcul enchaînera automatiquement.");
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer Tmi").clicked() { 
                    self.start_calc(CalcTab::Tmi); 
                }
                
                if let Some(data) = &self.tmi_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("Tmi", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::Tmi, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(tmi_data) = &self.tmi_data {
            self.render_calc_plot(ui, tmi_data, "Tmi");
            self.render_calculation_results(ui, tmi_data, "Tmi");
        }
    }

    fn render_k_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul de K", Some("Coefficient K"));
        ui.add_space(4.0);

        if self.tmi_data.is_none() || self.t600_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "Tmi/T600 manquants: le calcul enchaînera automatiquement.");
        }

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer K").clicked() { 
                    self.start_calc(CalcTab::K); 
                }
                
                if let Some(data) = &self.k_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("K", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::K, data); 
                    }
                }
            });
        });
        
        ui.add_space(15.0);
        
        if let Some(k_data) = &self.k_data {
            self.render_calc_plot(ui, k_data, "K");
            self.render_calculation_results(ui, k_data, "K");
        }
    }

    fn render_sapflow_tab(&mut self, ui: &mut egui::Ui) {
        section_header(ui, "Calcul du Flux de Sève", Some("Flux de sève basé sur K"));
        ui.add_space(4.0);

        if self.k_data.is_none() {
            info_banner(ui, BannerKind::Info, "Calcul automatique", "K manquant: le calcul enchaînera automatiquement.");
        }

        // Configuration des paramètres
        card(ui, |ui| {
            ui.label(egui::RichText::new("Paramètres").size(12.0).strong());
            ui.add_space(6.0);
            
            ui.horizontal(|ui| {
                ui.label("Alpha (α):");
                if ui.add(egui::DragValue::new(&mut self.sapflow_alpha).range(0.0..=100.0).speed(0.1)).changed() {
                    self.invalidate_from(CalcTab::SapFlow);
                }
            });

            ui.horizontal(|ui| {
                ui.label("Beta (β):");
                if ui.add(egui::DragValue::new(&mut self.sapflow_beta).range(0.0..=10.0).speed(0.1)).changed() {
                    self.invalidate_from(CalcTab::SapFlow);
                }
            });
        });

        ui.add_space(10.0);

        // Boutons d'action
        card(ui, |ui| {
            ui.horizontal(|ui| {
                if primary_button(ui, "🔄 Calculer Flux de Sève").clicked() { 
                    self.start_calc(CalcTab::SapFlow); 
                }
                
                if let Some(data) = &self.sapflow_data {
                    if ghost_button(ui, "💾 Exporter CSV").clicked() { 
                        self.export_results_csv("SapFlow", data); 
                    }
                }
                
                if ghost_button(ui, "📥 Importer CSV").clicked() {
                    if let Some(data) = self.import_results_csv() { 
                        self.assign_imported_stage(CalcTab::SapFlow, data); 
                    }
                }
            });
        });

        ui.add_space(15.0);

        if let Some(sapflow_data) = &self.sapflow_data {
            self.render_calc_plot(ui, sapflow_data, "Flux de sève");
            self.render_calculation_results(ui, sapflow_data, "Flux de sève");
        }
    }

    fn render_calculation_results(&self, ui: &mut egui::Ui, data: &[CalculationResult], title: &str) {
        card(ui, |ui| {
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new(format!("📊 Résultats {}", title)).size(12.0).strong());
                ui.label(egui::RichText::new(format!("({} lignes)", data.len())).size(10.0).color(egui::Color32::from_rgb(125, 135, 156)));
            });
            
            ui.add_space(10.0);

            // Colonnes à afficher (triées par nom)
            use std::collections::BTreeSet;
            let mut set = BTreeSet::new();
            for r in data { for k in r.values.keys() { set.insert(k.clone()); } }
            let columns: Vec<String> = set.into_iter().collect();

            // Précision: +3 décimales pour Tslope
            let decimals = if title == "Tslope" { 7 } else { 4 };

            egui::ScrollArea::horizontal()
                .max_height(500.0)
                .show(ui, |ui| {
                    TableBuilder::new(ui)
                        .striped(true)
                        .cell_layout(egui::Layout::left_to_right(egui::Align::Center))
                        .min_scrolled_height(0.0)
                        .column(Column::initial(140.0).at_least(100.0).resizable(true)) // TIMESTAMP
                        .columns(Column::initial(90.0).at_least(70.0).resizable(true), columns.len())
                        .header(24.0, |mut header| {
                            header.col(|ui| { 
                                ui.strong(egui::RichText::new("TIMESTAMP").size(11.0)); 
                            });
                            for col in &columns {
                                header.col(|ui| { 
                                    ui.strong(egui::RichText::new(col).size(11.0)); 
                                });
                            }
                        })
                        .body(|mut body| {
                            for point in data.iter().take(self.rows_per_page) {
                                body.row(22.0, |mut row| {
                                    row.col(|ui| { 
                                        ui.label(egui::RichText::new(point.timestamp.format("%Y-%m-%d %H:%M:%S").to_string()).size(11.0)); 
                                    });
                                    for col in &columns {
                                        row.col(|ui| {
                                            if let Some(&val) = point.values.get(col) {
                                                ui.label(egui::RichText::new(format!("{:.*}", decimals, val)).size(11.0));
                                            } else {
                                                ui.label(egui::RichText::new("-").size(11.0).color(egui::Color32::from_rgb(125, 135, 156)));
                                            }
                                        });
                                    }
                                });
                            }
                        });
                });
        });
    }

    fn render_calc_plot(&self, ui: &mut egui::Ui, data: &[CalculationResult], title: &str) {
        if data.is_empty() { return; }
        // Collect columns
        use std::collections::BTreeSet;
        let mut cols = BTreeSet::new();
        for r in data { for k in r.values.keys() { cols.insert(k.clone()); } }
        let columns: Vec<String> = cols.into_iter().collect();

        // Build line series for each column (subsample for performance if needed)
        let step = if data.len() > 5000 { data.len() / 2000 } else { 1 };

        let colors = [
            egui::Color32::from_rgb(59, 130, 246),  // Blue
            egui::Color32::from_rgb(34, 197, 94),   // Green
            egui::Color32::from_rgb(234, 179, 8),   // Amber
            egui::Color32::from_rgb(239, 68, 68),   // Red
            egui::Color32::from_rgb(168, 85, 247),  // Purple
            egui::Color32::from_rgb(6, 182, 212),   // Cyan
            egui::Color32::from_rgb(236, 72, 153),  // Pink
            egui::Color32::from_rgb(249, 115, 22),  // Orange
        ];

        card(ui, |ui| {
            ui.label(egui::RichText::new(format!("📈 Graphique {}", title)).size(12.0).strong());
            ui.add_space(8.0);

            Plot::new(format!("calc_plot_{}", title))
                .height(280.0)
                .legend(egui_plot::Legend::default())
                .allow_zoom(true)
                .allow_drag(true)
                .show(ui, |plot_ui| {
                    for (ci, col) in columns.iter().enumerate() {
                        let mut points: Vec<[f64; 2]> = Vec::with_capacity(data.len());
                        for (i, row) in data.iter().enumerate().step_by(step.max(1)) {
                            if let Some(&v) = row.values.get(col) {
                                let t = row.timestamp.timestamp_millis() as f64 / 1000.0;
                                if v.is_finite() { points.push([t, v]); }
                            }
                        }
                        if !points.is_empty() {
                            let line = Line::new(PlotPoints::new(points))
                                .name(col.clone())
                                .width(self.plot_settings.line_thickness)
                                .color(colors[ci % colors.len()]);
                            plot_ui.line(line);
                        }
                    }
                });
        });
    }

    fn perform_tslope_calculation(&mut self) {
        if let Some(imported) = &self.imported_data {
            let data_points = self.convert_to_datapoints(imported);
            // Calcule Tslope pour tous les capteurs (SF_ et TC_)
            let tslope = calculate_tslope(&data_points);
            self.tslope_data = Some(tslope);
            self.dirty_tslope = false;
        }
    }

    fn perform_baseline_calculation(&mut self) {
        if let (Some(imported), Some(tslope)) = (&self.imported_data, &self.tslope_data) {
            let data_points = self.convert_to_datapoints(imported);
            let baseline = calculate_baseline(&data_points, tslope, &TIMESTAMP_PATTERN);
            self.baseline_data = Some(baseline);
            self.dirty_baseline = false;
        }
    }

    fn perform_delta_t_calculation(&mut self) {
        if let (Some(imported), Some(baseline)) = (&self.imported_data, &self.baseline_data) {
            let data_points = self.convert_to_datapoints(imported);
            let delta_t = calculate_delta_t(&data_points, baseline);
            self.delta_t_data = Some(delta_t);
            self.dirty_delta_t = false;
        }
    }

    fn perform_t600_calculation(&mut self) {
        if let Some(delta_t) = &self.delta_t_data {
            let t600 = create_t600_dataframe(delta_t);
            self.t600_data = Some(t600);
            self.dirty_t600 = false;
        }
    }

    fn perform_tm_calculation(&mut self) {
        if let Some(t600) = &self.t600_data {
            let tm = calculate_tm(t600, self.tm_method);
            self.tm_data = Some(tm);
            self.dirty_tm = false;
        }
    }

    fn perform_stm_calculation(&mut self) {
        if let Some(tm) = &self.tm_data {
            let stm = calculate_stm(tm);
            self.stm_data = Some(stm);
            self.dirty_stm = false;
        }
    }

    fn perform_tmi_calculation(&mut self) {
        if let (Some(tm), Some(stm)) = (&self.tm_data, &self.stm_data) {
            let tmi = calculate_tmi(tm, stm);
            self.tmi_data = Some(tmi);
            self.dirty_tmi = false;
        }
    }

    fn perform_k_calculation(&mut self) {
        if let (Some(tmi), Some(t600)) = (&self.tmi_data, &self.t600_data) {
            let k = calculate_k(tmi, t600);
            self.k_data = Some(k);
            self.dirty_k = false;
        }
    }

    fn perform_sapflow_calculation(&mut self) {
        if let Some(k) = &self.k_data {
            let sapflow = calculate_sapflow(k, self.sapflow_alpha, self.sapflow_beta);
            self.sapflow_data = Some(sapflow);
            self.dirty_sapflow = false;
        }
    }

    fn convert_to_datapoints(&self, imported: &ImportedData) -> Vec<DataPoint> {
        use std::collections::HashMap;
        use chrono::{DateTime, NaiveDate, NaiveDateTime, Duration, Utc};

        // Helper: parser robuste pour TIMESTAMP
        fn parse_timestamp_any(s: &str) -> Option<DateTime<Utc>> {
            let s_trim = s.trim();
            // 1) ISO standard "YYYY-MM-DD HH:MM:SS"
            if let Ok(ndt) = NaiveDateTime::parse_from_str(s_trim, "%Y-%m-%d %H:%M:%S") {
                return Some(DateTime::<Utc>::from_naive_utc_and_offset(ndt, Utc));
            }
            // 2) ISO avec millisecondes
            if let Ok(ndt) = NaiveDateTime::parse_from_str(s_trim, "%Y-%m-%d %H:%M:%S%.f") {
                return Some(DateTime::<Utc>::from_naive_utc_and_offset(ndt, Utc));
            }
            // 3) RFC3339/ISO8601
            if let Ok(dt_fixed) = DateTime::parse_from_rfc3339(s_trim) {
                return Some(dt_fixed.with_timezone(&Utc));
            }
            // 4) Excel serial date (jours depuis 1899-12-30, fraction = temps)
            //    Essayer de parser comme f64 (remplacer virgule décimale si besoin)
            let s_num = s_trim.replace(',', ".");
            if let Ok(days) = s_num.parse::<f64>() {
                // Excel epoch
                let excel_epoch = NaiveDate::from_ymd_opt(1899, 12, 30)?.and_hms_opt(0, 0, 0)?;
                let total_seconds = (days * 86_400.0).round() as i64;
                let ndt = excel_epoch + Duration::seconds(total_seconds);
                return Some(DateTime::<Utc>::from_naive_utc_and_offset(ndt, Utc));
            }
            None
        }

        let mut datapoints = Vec::new();

        // Trouver l'index de la colonne TIMESTAMP par entête, sinon détection automatique par contenu
        let mut timestamp_col_idx = imported.headers.iter().position(|h|
            h.to_uppercase().contains("TIMESTAMP") ||
            h.to_uppercase().contains("TIME") ||
            h.to_uppercase().contains("DATE")
        );

        if timestamp_col_idx.is_none() {
            // Détection heuristique: chercher une colonne dont les premières valeurs se parsents en date/heure
            let max_check = imported.rows.len().min(10);
            for col in 0..imported.headers.len() {
                let mut ok_count = 0;
                for r in 0..max_check {
                    if let Some(cell) = imported.rows.get(r).and_then(|row| row.get(col)) {
                        if parse_timestamp_any(cell).is_some() { ok_count += 1; }
                    }
                }
                if ok_count >= (max_check / 2).max(1) {
                    timestamp_col_idx = Some(col);
                    break;
                }
            }
        }

        for row in &imported.rows {
            if let Some(ts_idx) = timestamp_col_idx {
                if let Some(ts_str) = row.get(ts_idx) {
                    if let Some(timestamp) = parse_timestamp_any(ts_str) {
                        let mut values = HashMap::new();
                        for (i, header) in imported.headers.iter().enumerate() {
                            if i != ts_idx {
                                if let Some(val_str) = row.get(i) {
                                    // Support virgule décimale
                                    let norm = val_str.replace(',', ".").trim().to_string();
                                    if let Ok(val) = norm.parse::<f64>() {
                                        values.insert(header.clone(), val);
                                    }
                                }
                            }
                        }
                        datapoints.push(DataPoint { timestamp, values });
                    }
                }
            }
        }

        // Trier par timestamp pour garantir l'ordre chronologique
        datapoints.sort_by_key(|p| p.timestamp);
        datapoints
    }
}

impl eframe::App for TimeSeriesApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        // 1) Récupérer les résultats des tâches en arrière-plan
        while let Ok(msg) = self.task_rx.try_recv() {
            match msg {
                TaskMessage::PreviewLoaded(res) => {
                    match res {
                        Ok(data) => {
                            self.preview_data = Some(data);
                            self.header_row = 0;
                            self.data_start_row = 1;
                            self.preview_scroll_offset = 0;
                        }
                        Err(_e) => {
                            // Optionnel: afficher une bannière d'erreur
                        }
                    }
                    self.is_busy = false;
                    self.busy_label.clear();
                }
                TaskMessage::ImportCompleted { imported, validation, report } => {
                    self.imported_data = Some(imported);
                    if let Some(v) = validation { self.timestamp_validation = Some(v); }
                    if let Some(r) = report { self.correction_report = Some(r); }
                    if let Some(data) = &self.imported_data {
                        self.selected_columns = vec![false; data.headers.len()];
                        self.viz_scroll_offset = 0;
                    }
                    self.is_busy = false;
                    self.busy_label.clear();
                }
                TaskMessage::CalcCompleted { stage, data } => {
                    // Assigner le résultat au bon endroit
                    match stage {
                        CalcTab::Tslope => { self.tslope_data = Some(data); }
                        CalcTab::Baseline => { self.baseline_data = Some(data); }
                        CalcTab::DeltaT => { self.delta_t_data = Some(data); }
                        CalcTab::T600 => { self.t600_data = Some(data); }
                        CalcTab::Tm => { self.tm_data = Some(data); }
                        CalcTab::Stm => { self.stm_data = Some(data); }
                        CalcTab::Tmi => { self.tmi_data = Some(data); }
                        CalcTab::K => { self.k_data = Some(data); }
                        CalcTab::SapFlow => { self.sapflow_data = Some(data); }
                    }
                    // Marquer cette étape comme propre et continuer la chaîne
                    self.set_dirty(stage, false);
                    self.in_progress_stage = None;
                    self.schedule_next_calc();
                }
                TaskMessage::EnvImported(res) => {
                    match res {
                        Ok(data) => {
                            self.env_imported_data = Some(data);
                        }
                        Err(_e) => {
                            // Optionnel: afficher une erreur
                        }
                    }
                    self.is_busy = false;
                    self.busy_label.clear();
                }
                TaskMessage::Error(_e) => {
                    self.is_busy = false;
                    self.busy_label.clear();
                }
            }
        }

        let theme = ui::theme::Theme::default();
        
        // Sidebar gauche
        egui::SidePanel::left("sidebar")
            .resizable(false)
            .default_width(200.0)
            .min_width(180.0)
            .show(ctx, |ui| {
                egui::Frame::none()
                    .fill(egui::Color32::from_rgb(10, 10, 12))
                    .inner_margin(egui::Margin::same(0.0))
                    .show(ui, |ui| {
                        // Header de la sidebar
                        ui.add_space(16.0);
                        ui.vertical_centered(|ui| {
                            ui.label(egui::RichText::new("⚡").size(28.0).color(theme.accent));
                            ui.label(egui::RichText::new("TTD Process").size(14.0).strong().color(theme.text));
                            ui.label(egui::RichText::new("Time Series").size(10.0).color(theme.text_muted));
                        });
                        ui.add_space(24.0);
                        ui.separator();
                        ui.add_space(16.0);
                        
                        // Navigation
                        ui.vertical(|ui| {
                            ui.style_mut().spacing.item_spacing.y = 4.0;
                            
                            // Bouton Import
                            let import_selected = self.current_tab == Tab::Import;
                            let import_response = ui.add(
                                egui::Button::new(
                                    egui::RichText::new("📥  Importation")
                                        .size(12.0)
                                        .color(if import_selected { theme.text } else { theme.text_muted })
                                )
                                .fill(if import_selected { 
                                    Color32::from_rgba_unmultiplied(99, 102, 241, 25) 
                                } else { 
                                    Color32::TRANSPARENT 
                                })
                                .stroke(egui::Stroke::NONE)
                                .rounding(egui::Rounding::same(6.0))
                                .min_size(egui::vec2(ui.available_width(), 36.0))
                            );
                            if import_response.clicked() {
                                self.current_tab = Tab::Import;
                            }
                            if import_response.hovered() {
                                ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
                            }
                            
                            // Bouton Calculs
                            let calcul_selected = self.current_tab == Tab::Calcul;
                            let calcul_response = ui.add(
                                egui::Button::new(
                                    egui::RichText::new("🧮  Calculs")
                                        .size(12.0)
                                        .color(if calcul_selected { theme.text } else { theme.text_muted })
                                )
                                .fill(if calcul_selected { 
                                    Color32::from_rgba_unmultiplied(99, 102, 241, 25) 
                                } else { 
                                    Color32::TRANSPARENT 
                                })
                                .stroke(egui::Stroke::NONE)
                                .rounding(egui::Rounding::same(6.0))
                                .min_size(egui::vec2(ui.available_width(), 36.0))
                            );
                            if calcul_response.clicked() {
                                self.current_tab = Tab::Calcul;
                            }
                            if calcul_response.hovered() {
                                ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
                            }
                            
                            // Bouton Visualisation
                            let viz_selected = self.current_tab == Tab::Visualization;
                            let viz_response = ui.add(
                                egui::Button::new(
                                    egui::RichText::new("📊  Visualisation")
                                        .size(12.0)
                                        .color(if viz_selected { theme.text } else { theme.text_muted })
                                )
                                .fill(if viz_selected { 
                                    Color32::from_rgba_unmultiplied(99, 102, 241, 25) 
                                } else { 
                                    Color32::TRANSPARENT 
                                })
                                .stroke(egui::Stroke::NONE)
                                .rounding(egui::Rounding::same(6.0))
                                .min_size(egui::vec2(ui.available_width(), 36.0))
                            );
                            if viz_response.clicked() {
                                self.current_tab = Tab::Visualization;
                            }
                            if viz_response.hovered() {
                                ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
                            }
                        });
                    });
            });

        egui::CentralPanel::default().show(ctx, |ui| {
            ui.add_space(8.0);

            // Contenu des onglets dans une zone scrollable verticalement
            egui::ScrollArea::vertical()
                .auto_shrink([false; 2])
                .show(ui, |ui| {
                    match self.current_tab {
                        Tab::Import => self.render_import_tab(ui),
                        Tab::Visualization => self.render_visualization_tab(ui),
                        Tab::Calcul => {
                            // Barre des sous-onglets de calcul compacte
                            ui.horizontal_wrapped(|ui| {
                                ui.style_mut().spacing.item_spacing.x = 4.0;
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::Tslope, egui::RichText::new("Tslope").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::Baseline, egui::RichText::new("Baseline").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::DeltaT, egui::RichText::new("ΔT").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::T600, egui::RichText::new("T600").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::Tm, egui::RichText::new("Tm").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::Stm, egui::RichText::new("sTm").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::Tmi, egui::RichText::new("Tmi").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::K, egui::RichText::new("K").size(11.0));
                                ui.selectable_value(&mut self.current_calc_tab, CalcTab::SapFlow, egui::RichText::new("Flux").size(11.0));
                            });

                            ui.add_space(8.0);
                            ui.separator();
                            ui.add_space(6.0);

                            match self.current_calc_tab {
                                CalcTab::Tslope => self.render_tslope_tab(ui),
                                CalcTab::Baseline => self.render_baseline_tab(ui),
                                CalcTab::DeltaT => self.render_delta_t_tab(ui),
                                CalcTab::T600 => self.render_t600_tab(ui),
                                CalcTab::Tm => self.render_tm_tab(ui),
                                CalcTab::Stm => self.render_stm_tab(ui),
                                CalcTab::Tmi => self.render_tmi_tab(ui),
                                CalcTab::K => self.render_k_tab(ui),
                                CalcTab::SapFlow => self.render_sapflow_tab(ui),
                            }
                        }
                    }
                });
        });

        // 3) Overlay de chargement au-dessus de l'UI
        if self.is_busy {
            egui::Area::new("busy_overlay".into())
                .anchor(egui::Align2::CENTER_CENTER, [0.0, 0.0])
                .interactable(false)
                .show(ctx, |ui| {
                    egui::Frame::window(ui.style().as_ref())
                        .rounding(egui::Rounding::same(10.0))
                        .inner_margin(egui::Margin::same(12.0))
                        .show(ui, |ui| {
                            ui.horizontal(|ui| {
                                ui.add(egui::Spinner::new());
                                ui.label(egui::RichText::new(if self.busy_label.is_empty() { "Traitement en cours..." } else { &self.busy_label }).size(13.0));
                            });
                        });
                });
            ctx.request_repaint();
        }
    }
}
