use chrono::{DateTime, Utc};
use polars::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProjectConfig {
    pub min_temp: f64,
    pub max_temp: f64,
    pub temp_columns: Vec<String>,
    pub pattern: Vec<i64>, // Pattern de timestamps en secondes
    pub auto_correct: bool,
}

impl Default for ProjectConfig {
    fn default() -> Self {
        Self {
            min_temp: -10.0,
            max_temp: 60.0,
            temp_columns: Vec::new(),
            pattern: vec![30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600],
            auto_correct: true,
        }
    }
}

#[derive(Debug, Clone)]
pub struct CalculationResults {
    pub tslope: Option<DataFrame>,
    pub baseline: Option<DataFrame>,
    pub delta_t: Option<DataFrame>,
    #[allow(dead_code)]
    pub t30: Option<DataFrame>,
    pub t600: Option<DataFrame>,
    pub tm: Option<DataFrame>,
    pub stm: Option<DataFrame>,
    pub tmi: Option<DataFrame>,
    pub k: Option<DataFrame>,
    pub sap_flow: Option<DataFrame>,
}

impl Default for CalculationResults {
    fn default() -> Self {
        Self {
            tslope: None,
            baseline: None,
            delta_t: None,
            t30: None,
            t600: None,
            tm: None,
            stm: None,
            tmi: None,
            k: None,
            sap_flow: None,
        }
    }
}

#[derive(Debug, Clone)]
pub struct ImportOptions {
    pub file_path: String,
    #[allow(dead_code)]
    pub sheet_name: Option<String>,
    pub header_row: usize,
    pub skip_before: usize,
    pub skip_between: usize,
    pub skip_after: usize,
    #[allow(dead_code)]
    pub date_format: String,
}

impl Default for ImportOptions {
    fn default() -> Self {
        Self {
            file_path: String::new(),
            sheet_name: None,
            header_row: 0,
            skip_before: 0,
            skip_between: 0,
            skip_after: 0,
            date_format: "%Y-%m-%d %H:%M:%S".to_string(),
        }
    }
}

#[derive(Debug, Clone)]
pub struct TimestampValidation {
    pub is_valid: bool,
    #[allow(dead_code)]
    pub errors: Vec<String>,
    pub anomalies_count: usize,
    #[allow(dead_code)]
    pub total_rows: usize,
}

/// Méthodes de calcul de Tm (température maximale nocturne)
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub enum TmMethod {
    /// Moyenne des N maximums entre 20h-8h (méthode par défaut)
    Default { nb_max_points: usize },
    /// Fenêtre glissante centrée
    MovingWindow { window_hours: usize },
    /// Maximum dans la période pré-aube
    Predawn { start_hour: u32, end_hour: u32 },
    /// Double régression avec lissage
    DoubleRegression { min_points: usize },
    /// Basé sur VPD et PAR (nécessite données environnementales)
    VpdPar { vpd_threshold: f64, par_threshold: f64 },
}

impl Default for TmMethod {
    fn default() -> Self {
        TmMethod::Default { nb_max_points: 3 }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SapFlowParams {
    pub sap_flow_constant: f64,
    pub dt_max_method: String,
    pub vpd_threshold: f64,
    pub solar_threshold: f64,
    pub max_days: i32,
    pub zero_start: i32,
    pub zero_end: i32,
    pub tm_method: TmMethod,  // Méthode de calcul de Tm
    pub alpha: f64,  // Coefficient α de Granier
    pub beta: f64,   // Exposant β de Granier
}

impl Default for SapFlowParams {
    fn default() -> Self {
        Self {
            sap_flow_constant: 12.95,
            dt_max_method: "pd".to_string(),
            vpd_threshold: 0.1,
            solar_threshold: 5.0,
            max_days: 7,
            zero_start: 60,  // 1h00 en minutes
            zero_end: 480,   // 8h00 en minutes
            tm_method: TmMethod::default(),
            alpha: 12.95,
            beta: 1.231,
        }
    }
}

#[derive(Debug, Clone)]
#[allow(dead_code)]
pub struct AggregationOptions {
    pub period: AggregationPeriod,
    pub operation: AggregationOperation,
    pub columns: Vec<String>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum AggregationPeriod {
    Daily,
    #[allow(dead_code)]
    Weekly,
    #[allow(dead_code)]
    Monthly,
    #[allow(dead_code)]
    Yearly,
}

#[derive(Debug, Clone, PartialEq)]
pub enum AggregationOperation {
    Mean,
    #[allow(dead_code)]
    Sum,
    #[allow(dead_code)]
    Min,
    #[allow(dead_code)]
    Max,
}

#[derive(Debug, Clone)]
#[allow(dead_code)]
pub struct VisualizationOptions {
    pub start_date: Option<DateTime<Utc>>,
    pub end_date: Option<DateTime<Utc>>,
    pub selected_columns: Vec<String>,
    pub show_legend: bool,
    pub show_grid: bool,
    pub colors: HashMap<String, [u8; 3]>,
}

impl Default for VisualizationOptions {
    fn default() -> Self {
        Self {
            start_date: None,
            end_date: None,
            selected_columns: Vec::new(),
            show_legend: true,
            show_grid: true,
            colors: HashMap::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum AppTab {
    Import,
    Visualization,
    Cleaning,
    #[allow(dead_code)]
    Aggregations,
    Calculations,
    Scenarios,
    #[allow(dead_code)]
    TmAndK,
    #[allow(dead_code)]
    AdvancedOutputs,
    Journal,
    Documentation,
}

#[derive(Debug, Clone, PartialEq)]
pub enum CalcStep {
    Tslope,
    Baseline,
    DeltaT,
    T600,
    Tm,
    STm,
    Tmi,
    K,
    SapFlow,
}

#[derive(Debug, Clone)]
pub struct LogEntry {
    pub timestamp: DateTime<Utc>,
    pub level: LogLevel,
    pub message: String,
}

#[derive(Debug, Clone, PartialEq)]
pub enum LogLevel {
    Info,
    Warning,
    Error,
    Success,
}

impl LogEntry {
    pub fn new(level: LogLevel, message: String) -> Self {
        Self {
            timestamp: Utc::now(),
            level,
            message,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum CleaningMethod {
    // Méthodes classiques - Détection d'outliers
    IQR,
    ZScore,
    MAD,
    // Méthodes classiques - Gap-filling
    LinearInterpolation,
    SplineInterpolation,
    ForwardFill,
    // Méthodes IA
    IsolationForest,
    LSTM,
    AutoEncoder,
}

// Système de scénarios
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Scenario {
    pub id: String,
    pub name: String,
    pub description: String,
    pub created_at: DateTime<Utc>,
    pub data_source: String, // Nom du fichier source
    
    // Paramètres de nettoyage
    pub cleaning_applied: bool,
    pub cleaning_method: Option<String>,
    pub cleaned_columns: Vec<String>,
    
    // Paramètres de calcul
    pub tm_method: TmMethod,
    pub sap_flow_params: SapFlowParams,
    
    // Résultats sauvegardés (sérialisés en JSON)
    pub results_summary: ScenarioResultsSummary,

    // Chemin CSV des séries sap_flow sauvegardées (pour visualisation multi-scénarios)
    pub sap_flow_path: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScenarioResultsSummary {
    pub tslope_cols: usize,
    pub baseline_cols: usize,
    pub tm_cols: usize,
    pub k_cols: usize,
    pub sap_flow_cols: usize,
    pub total_rows: usize,
    
    // Statistiques clés
    pub mean_sap_flow: Option<f64>,
    pub total_sap_flow: Option<f64>,
    pub date_range: (String, String),
    
    // Agrégations statistiques
    pub aggregations: Option<SapFlowAggregations>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SapFlowAggregations {
    // Statistiques globales (moyenne de toutes les colonnes)
    pub global_mean: f64,
    pub global_median: f64,
    pub global_std: f64,
    pub global_min: f64,
    pub global_max: f64,
    
    // Agrégations temporelles
    pub daily_mean: f64,
    pub daily_total: f64,
    pub weekly_mean: f64,
    pub weekly_total: f64,
    pub monthly_mean: f64,
    pub monthly_total: f64,
    
    // Nombre de périodes
    pub num_days: usize,
    pub num_weeks: usize,
    pub num_months: usize,
}

impl Default for ScenarioResultsSummary {
    fn default() -> Self {
        Self {
            tslope_cols: 0,
            baseline_cols: 0,
            tm_cols: 0,
            k_cols: 0,
            sap_flow_cols: 0,
            total_rows: 0,
            mean_sap_flow: None,
            total_sap_flow: None,
            date_range: (String::new(), String::new()),
            aggregations: None,
        }
    }
}

impl Scenario {
    pub fn new(name: String, description: String, data_source: String) -> Self {
        Self {
            id: uuid::Uuid::new_v4().to_string(),
            name,
            description,
            created_at: Utc::now(),
            data_source,
            cleaning_applied: false,
            cleaning_method: None,
            cleaned_columns: Vec::new(),
            tm_method: TmMethod::Default { nb_max_points: 5 },
            sap_flow_params: SapFlowParams::default(),
            results_summary: ScenarioResultsSummary::default(),
            sap_flow_path: None,
        }
    }
}
