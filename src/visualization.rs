use egui_plot::{Line, Plot, PlotPoints, Legend, Corner, PlotBounds, Points, BarChart, Bar};
use egui::Color32;
use polars::prelude::*;
use std::collections::HashMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SeriesStyle {
    Line,
    Bar,
    Points,
}

/// Structure pour gérer la visualisation des données
pub struct DataVisualizer {
    pub selected_columns: Vec<String>,
    pub colors: HashMap<String, Color32>,
    pub series_styles: HashMap<String, SeriesStyle>,
    #[allow(dead_code)]
    pub show_legend: bool,
    pub show_grid: bool,
    // Pour gérer le zoom avec clic droit (fonctionnalité future)
    #[allow(dead_code)]
    zoom_start: Option<egui::Pos2>,
    #[allow(dead_code)]
    zoom_end: Option<egui::Pos2>,
    // Bornes personnalisées pour gérer échelle par clic droit maintenu
    custom_bounds: Option<(f64, f64, f64, f64)>, // (x_min, x_max, y_min, y_max)
    // Indique si un drag au clic droit est en cours (pour initialiser depuis la vue courante)
    right_drag_active: bool,
}

impl Default for DataVisualizer {
    fn default() -> Self {
        Self {
            selected_columns: Vec::new(),
            colors: HashMap::new(),
            series_styles: HashMap::new(),
            show_legend: true,
            show_grid: true,
            zoom_start: None,
            zoom_end: None,
            custom_bounds: None,
            right_drag_active: false,
        }
    }
}

impl DataVisualizer {
    pub fn new() -> Self {
        Self::default()
    }

    /// Génère une couleur pour une colonne donnée
    #[allow(dead_code)]
    pub fn get_color_for_column(&mut self, col_name: &str, index: usize) -> Color32 {
        if let Some(&color) = self.colors.get(col_name) {
            return color;
        }

        // Palette de couleurs prédéfinies avec accent turquoise
        let palette = vec![
            Color32::from_rgb(0, 188, 212),   // Turquoise (principal)
            Color32::from_rgb(0, 229, 255),   // Cyan clair
            Color32::from_rgb(255, 152, 0),   // Orange
            Color32::from_rgb(156, 39, 176),  // Violet
            Color32::from_rgb(76, 175, 80),   // Vert
            Color32::from_rgb(244, 67, 54),   // Rouge
            Color32::from_rgb(255, 235, 59),  // Jaune
            Color32::from_rgb(33, 150, 243),  // Bleu
            Color32::from_rgb(233, 30, 99),   // Rose
            Color32::from_rgb(0, 150, 136),   // Teal
        ];

        let color = palette[index % palette.len()];
        self.colors.insert(col_name.to_string(), color);
        color
    }

    /// Affiche un graphique avec les données sélectionnées
    pub fn show_plot(
        &mut self,
        ui: &mut egui::Ui,
        data: &DataFrame,
        title: &str,
    ) -> egui::Response {
        if !data.get_column_names().contains(&"TIMESTAMP") {
            return ui.label("Erreur: colonne TIMESTAMP manquante");
        }

        let timestamp_col = match data.column("TIMESTAMP") {
            Ok(col) => col,
            Err(_) => return ui.label("Erreur: impossible de lire la colonne TIMESTAMP"),
        };

        let timestamps = match timestamp_col.datetime() {
            Ok(ts) => ts,
            Err(_) => return ui.label("Erreur: format de timestamp invalide"),
        };

        // Déterminer bornes par défaut à partir des données sélectionnées
        let mut x_min = f64::INFINITY;
        let mut x_max = f64::NEG_INFINITY;
        let mut y_min = f64::INFINITY;
        let mut y_max = f64::NEG_INFINITY;

        // Collecter min/max rapides pour initialiser les bornes si nécessaire
        // Note: on calculera aussi les points plus bas; on réutilise ces bornes
        let mut col_is_numeric: HashMap<String, bool> = HashMap::new();
        for col_name in &self.selected_columns {
            if let Ok(col) = data.column(col_name) {
                col_is_numeric.insert(col_name.clone(), col.dtype() == &DataType::Float64);
            }
        }

        // Calcul bornes x via timestamps (min/max)
        if let Some(min_ts) = timestamps.min() { x_min = (min_ts as f64) / 1_000_000.0; }
        if let Some(max_ts) = timestamps.max() { x_max = (max_ts as f64) / 1_000_000.0; }

        // Calcul bornes y via colonnes
        for col_name in &self.selected_columns {
            if col_is_numeric.get(col_name).copied().unwrap_or(false) {
                if let Ok(col) = data.column(col_name) {
                    if let Ok(values) = col.f64() {
                        for v in values.into_iter().flatten() {
                            y_min = y_min.min(v);
                            y_max = y_max.max(v);
                        }
                    }
                }
            }
        }
        if !y_min.is_finite() || !y_max.is_finite() || (y_max - y_min).abs() < f64::EPSILON {
            y_min = -1.0;
            y_max = 1.0;
        }
        if !x_min.is_finite() || !x_max.is_finite() || (x_max - x_min) <= 0.0 {
            x_min = 0.0;
            x_max = 1.0;
        }

        // Appliquer bornes personnalisées si présentes (sinon bornes calculées)
        let (_bx_min, _bx_max, _by_min, _by_max) = if let Some(b) = self.custom_bounds { b } else { (x_min, x_max, y_min, y_max) };

        let plot = Plot::new(title)
            .legend(Legend::default().position(Corner::RightTop))
            .show_axes([true, true])
            .show_grid(self.show_grid)
            .allow_zoom(true)
            .allow_drag(true)
            .allow_scroll(true)
            .allow_boxed_zoom(false)
            .allow_double_click_reset(true)
            .height(400.0)
            .set_margin_fraction(egui::vec2(0.1, 0.1))
            .x_axis_formatter(|mark, _range| {
                // Convertir les secondes en date lisible
                use chrono::{DateTime, Utc};
                let timestamp_secs = mark.value as i64;
                if let Some(dt) = DateTime::<Utc>::from_timestamp(timestamp_secs, 0) {
                    dt.format("%Y-%m-%d\n%H:%M:%S").to_string()
                } else {
                    format!("{:.0}", mark.value)
                }
            });

        let selected_cols = self.selected_columns.clone();
        let colors_map = self.colors.clone();
        
        let plot_resp = plot.show(ui, |plot_ui| {
            // Clic droit: initialiser à la vue courante, puis appliquer delta sans rescaler avant mouvement
            let (secondary_down_now, delta) = plot_ui.ctx().input(|i| (i.pointer.secondary_down(), i.pointer.delta()));
            if secondary_down_now {
                // Initialisation à la vue actuelle si nouveau drag
                if !self.right_drag_active {
                    let pb = plot_ui.plot_bounds();
                    let x1 = pb.min()[0];
                    let y1 = pb.min()[1];
                    let x2 = pb.max()[0];
                    let y2 = pb.max()[1];
                    self.custom_bounds = Some((x1, x2, y1, y2));
                    self.right_drag_active = true;
                }
                // Appliquer seulement s'il y a mouvement
                if (delta.x != 0.0) || (delta.y != 0.0) {
                    let (mut cx1, mut cx2, mut cy1, mut cy2) = self.custom_bounds.unwrap();
                    let ax_x = delta.x.abs() >= delta.y.abs();
                    let mut factor = 1.0;
                    if ax_x {
                        // Inverser la logique: glisser vers la droite augmente l'échelle (zoom out)
                        factor -= delta.x as f64 * 0.003;
                        factor = factor.clamp(0.5, 2.0);
                        let c = (cx1 + cx2) * 0.5;
                        let half = (cx2 - cx1) * 0.5 * factor.max(0.001);
                        cx1 = c - half;
                        cx2 = c + half;
                    } else {
                        factor -= delta.y as f64 * 0.003; // haut -> zoom in
                        factor = factor.clamp(0.5, 2.0);
                        let c = (cy1 + cy2) * 0.5;
                        let half = (cy2 - cy1) * 0.5 * factor.max(0.001);
                        cy1 = c - half;
                        cy2 = c + half;
                    }
                    self.custom_bounds = Some((cx1, cx2, cy1, cy2));
                    plot_ui.set_plot_bounds(PlotBounds::from_min_max([cx1, cy1], [cx2, cy2]));
                }
            } else {
                self.right_drag_active = false;
            }
            for (idx, col_name) in selected_cols.iter().enumerate() {
                if let Ok(col) = data.column(col_name) {
                    if let Ok(values) = col.f64() {
                        let points: Vec<[f64; 2]> = timestamps
                            .into_iter()
                            .zip(values.into_iter())
                            .filter_map(|(ts, val)| {
                                match (ts, val) {
                                    (Some(t), Some(v)) => {
                                        // Convertir le timestamp en secondes depuis epoch
                                        let x = t as f64 / 1_000_000.0;
                                        Some([x, v])
                                    }
                                    _ => None,
                                }
                            })
                            .collect();

                        if !points.is_empty() {
                            let color = if let Some(&c) = colors_map.get(col_name) {
                                c
                            } else {
                                let palette = vec![
                                    Color32::from_rgb(0, 188, 212),
                                    Color32::from_rgb(0, 229, 255),
                                    Color32::from_rgb(255, 152, 0),
                                    Color32::from_rgb(156, 39, 176),
                                    Color32::from_rgb(76, 175, 80),
                                    Color32::from_rgb(244, 67, 54),
                                    Color32::from_rgb(255, 235, 59),
                                    Color32::from_rgb(33, 150, 243),
                                    Color32::from_rgb(233, 30, 99),
                                    Color32::from_rgb(0, 150, 136),
                                ];
                                palette[idx % palette.len()]
                            };
                            let style = self.series_styles.get(col_name).copied().unwrap_or(SeriesStyle::Line);
                            match style {
                                SeriesStyle::Line => {
                                    let line = Line::new(PlotPoints::from(points)).color(color).name(col_name);
                                    plot_ui.line(line);
                                }
                                SeriesStyle::Points => {
                                    let pts = Points::new(PlotPoints::from(points)).color(color).radius(2.0).name(col_name);
                                    plot_ui.points(pts);
                                }
                                SeriesStyle::Bar => {
                                    let bars: Vec<Bar> = points.iter().map(|[x, y]| Bar::new(*x, *y).width(0.8)).collect();
                                    let chart = BarChart::new(bars).name(col_name).color(color);
                                    plot_ui.bar_chart(chart);
                                }
                            }
                        }
                    }
                }
            }
        });

        // La mise à l'échelle au clic droit est gérée dans le closure ci-dessus.

        // Double-clic: libérer les bornes personnalisées pour réactiver totalement pan/zoom intégrés
        if plot_resp.response.double_clicked() {
            self.custom_bounds = None;
        }

        plot_resp.response
    }

    /// Affiche un graphique de type box plot
    #[allow(dead_code)]
    pub fn show_box_plot(
        &mut self,
        ui: &mut egui::Ui,
        _data: &DataFrame,
        title: &str,
    ) -> egui::Response {
        // Pour l'instant, affichage simplifié
        // Une implémentation complète nécessiterait le calcul des quartiles
        ui.label(format!("Box plot: {}", title))
    }

    /// Affiche un histogramme
    #[allow(dead_code)]
    pub fn show_histogram(
        &mut self,
        ui: &mut egui::Ui,
        data: &DataFrame,
        column: &str,
        bins: usize,
    ) -> egui::Response {
        if let Ok(col) = data.column(column) {
            if let Ok(values) = col.f64() {
                let valid_values: Vec<f64> = values
                    .into_iter()
                    .filter_map(|v| v)
                    .collect();

                if valid_values.is_empty() {
                    return ui.label("Aucune donnée à afficher");
                }

                let min = valid_values.iter().cloned().fold(f64::INFINITY, f64::min);
                let max = valid_values.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
                let bin_width = (max - min) / bins as f64;

                let mut histogram = vec![0; bins];
                for &value in &valid_values {
                    let bin_idx = ((value - min) / bin_width).floor() as usize;
                    let bin_idx = bin_idx.min(bins - 1);
                    histogram[bin_idx] += 1;
                }

                let plot = Plot::new(format!("histogram_{}", column))
                    .show_axes([true, true])
                    .show_grid(true)
                    .allow_zoom(true)
                    .height(300.0);

                return plot.show(ui, |plot_ui| {
                    let bars: Vec<[f64; 2]> = histogram
                        .iter()
                        .enumerate()
                        .map(|(i, &count)| {
                            let x = min + (i as f64 + 0.5) * bin_width;
                            [x, count as f64]
                        })
                        .collect();

                    let line = Line::new(PlotPoints::from(bars))
                        .color(Color32::from_rgb(0, 188, 212))
                        .name(column);
                    plot_ui.line(line);
                })
                .response;
            }
        }

        ui.label("Erreur: impossible d'afficher l'histogramme")
    }

    /// Calcule et affiche des statistiques descriptives
    #[allow(dead_code)]
    pub fn show_statistics(
        &self,
        ui: &mut egui::Ui,
        data: &DataFrame,
        column: &str,
    ) {
        if let Ok(col) = data.column(column) {
            if let Ok(values) = col.f64() {
                let valid_values: Vec<f64> = values
                    .into_iter()
                    .filter_map(|v| v)
                    .collect();

                if valid_values.is_empty() {
                    ui.label("Aucune donnée disponible");
                    return;
                }

                let count = valid_values.len();
                let sum: f64 = valid_values.iter().sum();
                let mean = sum / count as f64;
                
                let min = valid_values.iter().cloned().fold(f64::INFINITY, f64::min);
                let max = valid_values.iter().cloned().fold(f64::NEG_INFINITY, f64::max);

                let variance = valid_values
                    .iter()
                    .map(|&x| (x - mean).powi(2))
                    .sum::<f64>() / count as f64;
                let std_dev = variance.sqrt();

                ui.heading(format!("Statistiques: {}", column));
                ui.separator();
                
                egui::Grid::new(format!("stats_grid_{}", column))
                    .num_columns(2)
                    .spacing([40.0, 4.0])
                    .striped(true)
                    .show(ui, |ui| {
                        ui.label("Nombre de valeurs:");
                        ui.label(format!("{}", count));
                        ui.end_row();

                        ui.label("Moyenne:");
                        ui.label(format!("{:.4}", mean));
                        ui.end_row();

                        ui.label("Écart-type:");
                        ui.label(format!("{:.4}", std_dev));
                        ui.end_row();

                        ui.label("Minimum:");
                        ui.label(format!("{:.4}", min));
                        ui.end_row();

                        ui.label("Maximum:");
                        ui.label(format!("{:.4}", max));
                        ui.end_row();
                    });
            }
        }
    }
}

/// Crée une table pour afficher les données
#[allow(dead_code)]
pub fn show_dataframe_table(ui: &mut egui::Ui, data: &DataFrame, max_rows: usize) {
    use egui_extras::{TableBuilder, Column};

    let num_rows = data.height().min(max_rows);
    let num_cols = data.width();

    TableBuilder::new(ui)
        .striped(true)
        .resizable(true)
        .cell_layout(egui::Layout::left_to_right(egui::Align::Center))
        .columns(Column::auto(), num_cols)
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
                            let value = col.get(row_idx).unwrap();
                            ui.label(format!("{}", value));
                        });
                    }
                });
            }
        });
}

/// Génère un gradient de couleurs
#[allow(dead_code)]
pub fn generate_color_gradient(start: Color32, end: Color32, steps: usize) -> Vec<Color32> {
    let mut colors = Vec::with_capacity(steps);
    
    for i in 0..steps {
        let t = i as f32 / (steps - 1) as f32;
        let r = (start.r() as f32 * (1.0 - t) + end.r() as f32 * t) as u8;
        let g = (start.g() as f32 * (1.0 - t) + end.g() as f32 * t) as u8;
        let b = (start.b() as f32 * (1.0 - t) + end.b() as f32 * t) as u8;
        colors.push(Color32::from_rgb(r, g, b));
    }
    
    colors
}
