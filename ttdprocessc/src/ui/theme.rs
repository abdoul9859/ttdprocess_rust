use egui::{Color32, Context, FontDefinitions, FontFamily, Rounding, Stroke, Style, Visuals};

#[derive(Clone, Copy)]
pub struct Theme {
    pub accent: Color32,
    pub surface: Color32,
    pub surface_alt: Color32,
    pub panel: Color32,
    pub text: Color32,
    pub text_muted: Color32,
    pub success: Color32,
    pub warning: Color32,
    pub error: Color32,
}

impl Default for Theme {
    fn default() -> Self {
        Self {
            accent: Color32::from_rgb(99, 102, 241),      // Indigo #6366F1
            surface: Color32::from_rgb(10, 10, 12),       // Noir profond #0A0A0C
            surface_alt: Color32::from_rgb(18, 18, 22),   // Gris très foncé #121216
            panel: Color32::from_rgb(14, 14, 17),         // #0E0E11
            text: Color32::from_rgb(226, 232, 240),       // Gris très clair #E2E8F0
            text_muted: Color32::from_rgb(125, 135, 156), // Gris moyen #7D879C
            success: Color32::from_rgb(16, 185, 129),     // Vert #10B981
            warning: Color32::from_rgb(251, 146, 60),     // Orange #FB923C
            error: Color32::from_rgb(248, 113, 113),      // Rouge #F87171
        }
    }
}

pub fn apply_theme(ctx: &Context) {
    install_fonts(ctx);

    let theme = Theme::default();

    // Visuals (dark) - Design moderne amélioré
    let mut visuals = Visuals::dark();
    visuals.override_text_color = Some(theme.text);
    
    // Widgets inactifs - bordure subtile
    visuals.widgets.inactive.bg_fill = theme.panel;
    visuals.widgets.inactive.fg_stroke = Stroke::new(1.5, Color32::from_rgba_unmultiplied(99, 102, 241, 40));
    visuals.widgets.inactive.rounding = Rounding::same(10.0);
    
    // Widgets survolés - effet lumineux
    visuals.widgets.hovered.bg_fill = Color32::from_rgb(30, 33, 45);
    visuals.widgets.hovered.fg_stroke = Stroke::new(2.0, Color32::from_rgba_unmultiplied(99, 102, 241, 120));
    visuals.widgets.hovered.expansion = 1.0;
    
    // Widgets actifs - accent prononcé
    visuals.widgets.active.bg_fill = Color32::from_rgba_unmultiplied(99, 102, 241, 25);
    visuals.widgets.active.fg_stroke = Stroke::new(2.0, theme.accent);
    
    visuals.selection.bg_fill = theme.accent;
    visuals.selection.stroke = Stroke::new(1.5, Color32::from_rgb(147, 197, 253));
    visuals.panel_fill = theme.panel;
    visuals.extreme_bg_color = theme.surface;

    visuals.widgets.noninteractive.bg_fill = theme.panel;
    visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0, theme.text_muted);

    visuals.hyperlink_color = Color32::from_rgb(147, 197, 253); // Bleu clair
    visuals.window_rounding = Rounding::same(12.0);
    visuals.window_shadow = egui::epaint::Shadow { 
        offset: egui::vec2(0.0, 8.0), 
        blur: 24.0, 
        spread: 0.0, 
        color: Color32::from_rgba_unmultiplied(0, 0, 0, 180) 
    };
    visuals.popup_shadow = egui::epaint::Shadow { 
        offset: egui::vec2(0.0, 6.0), 
        blur: 20.0, 
        spread: 0.0, 
        color: Color32::from_rgba_unmultiplied(0, 0, 0, 160) 
    };

    ctx.set_visuals(visuals);

    // Style (spacing, rounding, text sizes) - Compact
    let mut style: Style = (*ctx.style()).clone();
    style.spacing.item_spacing = egui::vec2(8.0, 6.0);
    style.spacing.window_margin = egui::Margin::same(12.0);
    style.spacing.button_padding = egui::vec2(12.0, 8.0);
    style.spacing.indent = 16.0;
    style.spacing.slider_width = 150.0;
    
    // Arrondis modernisés
    style.visuals.widgets.inactive.rounding = Rounding::same(10.0);
    style.visuals.widgets.active.rounding = Rounding::same(10.0);
    style.visuals.widgets.hovered.rounding = Rounding::same(10.0);
    style.visuals.widgets.open.rounding = Rounding::same(10.0);

    // Text styles - Compact
    use egui::{TextStyle, FontId};
    style.text_styles.insert(TextStyle::Heading, FontId::new(16.0, FontFamily::Proportional));
    style.text_styles.insert(TextStyle::Body, FontId::new(13.0, FontFamily::Proportional));
    style.text_styles.insert(TextStyle::Monospace, FontId::new(12.0, FontFamily::Monospace));
    style.text_styles.insert(TextStyle::Button, FontId::new(13.0, FontFamily::Proportional));
    style.text_styles.insert(TextStyle::Small, FontId::new(11.0, FontFamily::Proportional));

    ctx.set_style(style);
}

pub fn install_fonts(ctx: &Context) {
    // Use egui default fonts for portability. If you want a custom font, embed it via include_bytes! and register it here.
    let fonts = FontDefinitions::default();
    ctx.set_fonts(fonts);
}
