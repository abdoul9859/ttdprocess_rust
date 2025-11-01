use anyhow::Result;
use std::fs;
use std::path::Path;
use std::collections::HashMap;
use chrono::{Utc, Datelike, TimeZone};
use polars::prelude::*;
use crate::types::*;

/// Sauvegarde un scénario dans un fichier JSON
pub fn save_scenario(scenario: &Scenario, folder: &str) -> Result<()> {
    // Créer le dossier s'il n'existe pas
    fs::create_dir_all(folder)?;
    
    let filename = format!("{}/{}.json", folder, scenario.id);
    let json = serde_json::to_string_pretty(scenario)?;
    fs::write(filename, json)?;
    
    Ok(())
}

/// Charge tous les scénarios depuis un dossier
pub fn load_scenarios(folder: &str) -> Result<Vec<Scenario>> {
    let mut scenarios = Vec::new();
    
    if !Path::new(folder).exists() {
        return Ok(scenarios);
    }
    
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let path = entry.path();
        
        if path.extension().and_then(|s| s.to_str()) == Some("json") {
            let content = fs::read_to_string(&path)?;
            if let Ok(scenario) = serde_json::from_str::<Scenario>(&content) {
                scenarios.push(scenario);
            }
        }
    }
    
    // Trier par date de création (plus récent en premier)
    scenarios.sort_by(|a, b| b.created_at.cmp(&a.created_at));
    
    Ok(scenarios)
}

/// Supprime un scénario
pub fn delete_scenario(scenario_id: &str, folder: &str) -> Result<()> {
    let filename = format!("{}/{}.json", folder, scenario_id);
    if Path::new(&filename).exists() {
        fs::remove_file(filename)?;
    }
    Ok(())
}

/// Crée un résumé des résultats pour un scénario
pub fn create_results_summary(results: &CalculationResults) -> ScenarioResultsSummary {
    let mut summary = ScenarioResultsSummary::default();
    
    if let Some(ref tslope) = results.tslope {
        summary.tslope_cols = tslope.width().saturating_sub(1); // -1 pour TIMESTAMP
        summary.total_rows = tslope.height();
    }
    
    if let Some(ref baseline) = results.baseline {
        summary.baseline_cols = baseline.width().saturating_sub(1);
    }
    
    if let Some(ref tm) = results.tm {
        summary.tm_cols = tm.width().saturating_sub(1);
    }
    
    if let Some(ref k) = results.k {
        summary.k_cols = k.width().saturating_sub(1);
    }
    
    if let Some(ref sap_flow) = results.sap_flow {
        summary.sap_flow_cols = sap_flow.width().saturating_sub(1);
        
        // Calculer statistiques de flux de sève
        let col_names: Vec<String> = sap_flow.get_column_names()
            .iter()
            .filter(|&name| *name != "TIMESTAMP")
            .map(|s| s.to_string())
            .collect();
        
        if !col_names.is_empty() {
            // Calculer la moyenne par colonne, puis la moyenne des moyennes
            let mut col_means: Vec<f64> = Vec::new();
            let mut all_values: Vec<f64> = Vec::new();
            
            for col_name in &col_names {
                if let Ok(col) = sap_flow.column(col_name) {
                    if let Ok(values) = col.f64() {
                        let valid_values: Vec<f64> = values.into_iter().filter_map(|v| v).collect();
                        if !valid_values.is_empty() {
                            let mean = valid_values.iter().sum::<f64>() / valid_values.len() as f64;
                            col_means.push(mean);
                            all_values.extend(valid_values);
                        }
                    }
                }
            }
            
            if !col_means.is_empty() {
                // Moyenne des moyennes de chaque colonne
                summary.mean_sap_flow = Some(col_means.iter().sum::<f64>() / col_means.len() as f64);
                summary.total_sap_flow = Some(all_values.iter().sum());
            }
            
            // Calculer les agrégations détaillées
            if !all_values.is_empty() {
                summary.aggregations = calculate_aggregations(sap_flow, &col_names, &all_values);
            }
        }
        
        // Extraire la plage de dates
        if let Ok(ts_col) = sap_flow.column("TIMESTAMP") {
            if let Ok(ts_values) = ts_col.datetime() {
                let timestamps: Vec<i64> = ts_values.into_iter().filter_map(|v| v).collect();
                if !timestamps.is_empty() {
                    let min_ts = timestamps.iter().min().unwrap();
                    let max_ts = timestamps.iter().max().unwrap();
                    
                    use chrono::{Utc, TimeZone};
                    let min_dt = Utc.timestamp_opt(*min_ts / 1_000_000, 0).unwrap();
                    let max_dt = Utc.timestamp_opt(*max_ts / 1_000_000, 0).unwrap();
                    
                    summary.date_range = (
                        min_dt.format("%Y-%m-%d").to_string(),
                        max_dt.format("%Y-%m-%d").to_string()
                    );
                }
            }
        }
    }
    
    summary
}

/// Calcule les agrégations statistiques détaillées
#[allow(dead_code)]
pub fn calculate_aggregations_public(
    sap_flow: &DataFrame,
    col_names: &[String],
    all_values: &[f64],
) -> Option<SapFlowAggregations> {
    calculate_aggregations(sap_flow, col_names, all_values)
}

/// Calcule les agrégations statistiques détaillées (fonction interne)
fn calculate_aggregations(
    sap_flow: &DataFrame,
    col_names: &[String],
    all_values: &[f64],
) -> Option<SapFlowAggregations> {
    if all_values.is_empty() {
        return None;
    }
    
    // Statistiques globales
    let mut sorted_values = all_values.to_vec();
    sorted_values.sort_by(|a, b| a.partial_cmp(b).unwrap());
    
    let global_mean = all_values.iter().sum::<f64>() / all_values.len() as f64;
    let global_median = if sorted_values.len() % 2 == 0 {
        (sorted_values[sorted_values.len() / 2 - 1] + sorted_values[sorted_values.len() / 2]) / 2.0
    } else {
        sorted_values[sorted_values.len() / 2]
    };
    
    let variance = all_values.iter()
        .map(|v| (v - global_mean).powi(2))
        .sum::<f64>() / all_values.len() as f64;
    let global_std = variance.sqrt();
    
    let global_min = sorted_values[0];
    let global_max = sorted_values[sorted_values.len() - 1];
    
    // Agrégations temporelles
    let mut daily_totals: HashMap<String, f64> = HashMap::new();
    let mut weekly_totals: HashMap<u32, f64> = HashMap::new();
    let mut monthly_totals: HashMap<String, f64> = HashMap::new();
    
    // Extraire les timestamps et calculer les agrégations
    if let Ok(ts_col) = sap_flow.column("TIMESTAMP") {
        if let Ok(ts_values) = ts_col.datetime() {
            let num_rows = sap_flow.height();
            
            for row_idx in 0..num_rows {
                if let Some(ts_micros) = ts_values.get(row_idx) {
                    let dt = Utc.timestamp_opt(ts_micros / 1_000_000, 0).unwrap();
                    let date_key = dt.format("%Y-%m-%d").to_string();
                    let week_key = dt.iso_week().week();
                    let month_key = dt.format("%Y-%m").to_string();
                    
                    // Calculer la moyenne des valeurs de cette ligne
                    let mut row_sum = 0.0;
                    let mut row_count = 0;
                    
                    for col_name in col_names {
                        if let Ok(col) = sap_flow.column(col_name) {
                            if let Ok(values) = col.f64() {
                                if let Some(val) = values.get(row_idx) {
                                    row_sum += val;
                                    row_count += 1;
                                }
                            }
                        }
                    }
                    
                    if row_count > 0 {
                        let row_mean = row_sum / row_count as f64;
                        *daily_totals.entry(date_key).or_insert(0.0) += row_mean;
                        *weekly_totals.entry(week_key).or_insert(0.0) += row_mean;
                        *monthly_totals.entry(month_key).or_insert(0.0) += row_mean;
                    }
                }
            }
        }
    }
    
    // Calculer les moyennes et totaux
    let num_days = daily_totals.len();
    let num_weeks = weekly_totals.len();
    let num_months = monthly_totals.len();
    
    let daily_total = if !daily_totals.is_empty() {
        daily_totals.values().sum::<f64>() / num_days as f64
    } else {
        0.0
    };
    
    let weekly_total = if !weekly_totals.is_empty() {
        weekly_totals.values().sum::<f64>() / num_weeks as f64
    } else {
        0.0
    };
    
    let monthly_total = if !monthly_totals.is_empty() {
        monthly_totals.values().sum::<f64>() / num_months as f64
    } else {
        0.0
    };
    
    Some(SapFlowAggregations {
        global_mean,
        global_median,
        global_std,
        global_min,
        global_max,
        daily_mean: daily_total / 48.0, // 48 mesures par jour (toutes les 30 min)
        daily_total,
        weekly_mean: weekly_total / (7.0 * 48.0),
        weekly_total,
        monthly_mean: monthly_total / (30.0 * 48.0),
        monthly_total,
        num_days,
        num_weeks,
        num_months,
    })
}
