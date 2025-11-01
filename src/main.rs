mod app;
mod calculations;
mod data_loader;
mod timestamp_utils;
mod visualization;
mod types;
mod data_cleaning;
mod scenarios;

use eframe::egui;

fn main() -> eframe::Result<()> {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1400.0, 900.0])
            .with_min_inner_size([1000.0, 600.0])
            .with_icon(
                eframe::icon_data::from_png_bytes(&include_bytes!("../assets/icon.png")[..])
                    .unwrap_or_default(),
            ),
        ..Default::default()
    };

    eframe::run_native(
        "TTDProcess - Analyse de Flux de Sève",
        options,
        Box::new(|cc| {
            // Configuration du style sombre personnalisé
            let mut style = egui::Style::default();
            style.visuals = egui::Visuals::dark();
            
            // Couleurs personnalisées
            style.visuals.window_fill = egui::Color32::from_rgb(45, 45, 45); // #2d2d2d
            style.visuals.panel_fill = egui::Color32::from_rgb(35, 35, 35);
            style.visuals.extreme_bg_color = egui::Color32::from_rgb(25, 25, 25);
            style.visuals.faint_bg_color = egui::Color32::from_rgba_premultiplied(45, 45, 45, 128);
            
            // Couleur d'accent turquoise/cyan
            style.visuals.selection.bg_fill = egui::Color32::from_rgb(0, 188, 212); // Turquoise
            style.visuals.selection.stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(0, 229, 255));
            style.visuals.widgets.active.bg_fill = egui::Color32::from_rgb(0, 188, 212);
            style.visuals.widgets.hovered.bg_fill = egui::Color32::from_rgb(0, 150, 170);
            style.visuals.widgets.inactive.bg_fill = egui::Color32::from_rgb(55, 55, 55);
            
            // Bordures et séparateurs
            style.visuals.widgets.noninteractive.bg_stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(60, 60, 60));
            style.visuals.window_stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(70, 70, 70));
            
            cc.egui_ctx.set_style(style);
            
            Ok(Box::new(app::TTDProcessApp::new(cc)))
        }),
    )
}
