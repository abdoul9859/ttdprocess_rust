use egui::{self, Color32, Frame, Margin, Rounding, RichText, Ui};
use super::theme::Theme;

pub fn primary_button(ui: &mut Ui, label: &str) -> egui::Response {
    let theme = Theme::default();
    let button = egui::Button::new(RichText::new(label).size(12.0).color(Color32::WHITE))
        .fill(theme.accent)
        .stroke(egui::Stroke::new(0.0, Color32::TRANSPARENT))
        .rounding(Rounding::same(6.0))
        .min_size(egui::vec2(0.0, 32.0));
    
    let response = ui.add(button);
    
    // Effet hover avec bordure lumineuse
    if response.hovered() {
        ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
    }
    
    response
}

pub fn ghost_button(ui: &mut Ui, label: &str) -> egui::Response {
    let theme = Theme::default();
    let button = egui::Button::new(RichText::new(label).size(12.0).color(theme.text))
        .fill(Color32::from_rgba_unmultiplied(99, 102, 241, 10))
        .stroke(egui::Stroke::new(1.0, Color32::from_rgba_unmultiplied(99, 102, 241, 60)))
        .rounding(Rounding::same(6.0))
        .min_size(egui::vec2(0.0, 32.0));
    
    let response = ui.add(button);
    
    if response.hovered() {
        ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
    }
    
    response
}

#[allow(dead_code)]
pub fn danger_button(ui: &mut Ui, label: &str) -> egui::Response {
    let theme = Theme::default();
    let button = egui::Button::new(RichText::new(label).color(Color32::WHITE).strong())
        .fill(theme.error)
        .stroke(egui::Stroke::new(0.0, Color32::TRANSPARENT))
        .rounding(Rounding::same(10.0))
        .min_size(egui::vec2(0.0, 42.0));
    
    let response = ui.add(button);
    
    if response.hovered() {
        ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
    }
    
    response
}

pub fn card(ui: &mut Ui, add_contents: impl FnOnce(&mut Ui)) {
    let theme = Theme::default();
    Frame::none()
        .fill(theme.surface_alt)
        .stroke(egui::Stroke::new(1.0, Color32::from_rgba_unmultiplied(99, 102, 241, 20)))
        .rounding(Rounding::same(8.0))
        .inner_margin(Margin::same(12.0))
        .shadow(egui::epaint::Shadow { 
            offset: egui::vec2(0.0, 2.0), 
            blur: 12.0, 
            spread: 0.0, 
            color: Color32::from_rgba_unmultiplied(0, 0, 0, 100) 
        })
        .show(ui, |ui| {
            add_contents(ui);
        });
}

#[allow(dead_code)]
pub enum BannerKind { Info, Success, Warning, Error }

pub fn info_banner(ui: &mut Ui, kind: BannerKind, title: &str, body: &str) {
    let theme = Theme::default();
    let (bg, border_color, title_color, icon) = match kind {
        BannerKind::Info => (
            Color32::from_rgba_unmultiplied(99, 102, 241, 20), 
            Color32::from_rgba_unmultiplied(99, 102, 241, 100),
            Color32::from_rgb(147, 197, 253),
            "ℹ️"
        ),
        BannerKind::Success => (
            Color32::from_rgba_unmultiplied(16, 185, 129, 20), 
            Color32::from_rgba_unmultiplied(16, 185, 129, 100),
            theme.success, 
            "✓"
        ),
        BannerKind::Warning => (
            Color32::from_rgba_unmultiplied(251, 146, 60, 20), 
            Color32::from_rgba_unmultiplied(251, 146, 60, 100),
            theme.warning, 
            "⚠"
        ),
        BannerKind::Error => (
            Color32::from_rgba_unmultiplied(248, 113, 113, 20), 
            Color32::from_rgba_unmultiplied(248, 113, 113, 100),
            theme.error, 
            "⛔"
        ),
    };

    Frame::none()
        .fill(bg)
        .stroke(egui::Stroke::new(1.5, border_color))
        .rounding(Rounding::same(10.0))
        .inner_margin(Margin::same(16.0))
        .show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.label(RichText::new(icon).size(20.0));
                ui.add_space(4.0);
                ui.vertical(|ui| {
                    ui.label(RichText::new(title).color(title_color).strong().size(15.0));
                    if !body.is_empty() {
                        ui.add_space(2.0);
                        ui.label(RichText::new(body).color(theme.text_muted).size(13.0));
                    }
                });
            });
        });
}

pub fn section_header(ui: &mut Ui, title: &str, subtitle: Option<&str>) {
    let theme = Theme::default();
    ui.label(RichText::new(title).size(15.0).strong().color(theme.text));
    if let Some(sub) = subtitle {
        ui.add_space(2.0);
        ui.label(RichText::new(sub).size(11.0).color(theme.text_muted));
    }
    ui.add_space(8.0);
}
