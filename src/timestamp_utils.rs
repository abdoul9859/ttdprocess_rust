use polars::prelude::*;
use chrono::{DateTime, NaiveDateTime, Utc};
use anyhow::{Result, Context};
use crate::types::TimestampValidation;

/// Vérifie si le pattern de timestamps correspond au pattern attendu
pub fn check_timestamp_pattern(
    data: &DataFrame,
    pattern: &[i64],
) -> Result<TimestampValidation> {
    if !data.get_column_names().contains(&"TIMESTAMP") {
        anyhow::bail!("La colonne TIMESTAMP est requise");
    }

    // Valider le pattern
    if pattern.is_empty() {
        anyhow::bail!("Le pattern est vide");
    }
    if pattern.iter().any(|&p| p <= 0) {
        anyhow::bail!("Le pattern doit contenir uniquement des pas strictement positifs (secondes)");
    }

    let timestamp_col = data.column("TIMESTAMP")?;
    // Accepter Datetime ou Int64 (microsecondes)
    let ts_vals: Vec<i64> = match timestamp_col.dtype() {
        DataType::Datetime(_, _) => timestamp_col
            .datetime()?
            .into_iter()
            .flatten()
            .collect(),
        DataType::Int64 => timestamp_col
            .i64()?
            .into_iter()
            .flatten()
            .collect(),
        _ => anyhow::bail!("Type de TIMESTAMP non supporté: {:?}", timestamp_col.dtype()),
    };

    let mut errors = Vec::new();
    let mut anomalies_count = 0;
    let total_rows = ts_vals.len();
    
    if total_rows < 2 {
        return Ok(TimestampValidation {
            is_valid: true,
            errors,
            anomalies_count: 0,
            total_rows,
        });
    }

    let mut pattern_pos = 0;
    for i in 0..total_rows - 1 {
        let current = ts_vals[i];
        let next = ts_vals[i + 1];
        let expected_diff = pattern[pattern_pos];
        let actual_diff = (next - current) / 1_000_000; // Convertir en secondes
        // Tolérance de ±5 secondes
        if (actual_diff - expected_diff).abs() > 5 {
            anomalies_count += 1;
            if errors.len() < 10 {
                errors.push(format!(
                    "Ligne {}: écart attendu {}s, trouvé {}s",
                    i + 1,
                    expected_diff,
                    actual_diff
                ));
            }
        }
        pattern_pos = (pattern_pos + 1) % pattern.len();
    }

    let is_valid = anomalies_count == 0;
    
    if !is_valid && errors.len() >= 10 {
        errors.push(format!("... et {} autres anomalies", anomalies_count - 10));
    }

    Ok(TimestampValidation {
        is_valid,
        errors,
        anomalies_count,
        total_rows,
    })
}

/// Ajoute les timestamps manquants selon le pattern et interpole les valeurs
pub fn add_missing_dates_and_interpolate(
    data: &DataFrame,
    pattern: &[i64],
) -> Result<DataFrame> {
    if !data.get_column_names().contains(&"TIMESTAMP") {
        anyhow::bail!("La colonne TIMESTAMP est requise");
    }

    // Valider le pattern
    if pattern.is_empty() {
        anyhow::bail!("Le pattern est vide");
    }
    if pattern.iter().any(|&p| p <= 0) {
        anyhow::bail!("Le pattern doit contenir uniquement des pas strictement positifs (secondes)");
    }

    let timestamp_col = data.column("TIMESTAMP")?;
    // Accepter Datetime ou Int64 (microsecondes)
    let ts_vals: Vec<i64> = match timestamp_col.dtype() {
        DataType::Datetime(_, _) => timestamp_col
            .datetime()?
            .into_iter()
            .flatten()
            .collect(),
        DataType::Int64 => timestamp_col
            .i64()?
            .into_iter()
            .flatten()
            .collect(),
        _ => anyhow::bail!("Type de TIMESTAMP non supporté: {:?}", timestamp_col.dtype()),
    };

    if ts_vals.len() < 2 {
        return Ok(data.clone());
    }

    // Construire une liste de tous les timestamps attendus
    let mut expected_timestamps: Vec<i64> = Vec::new();
    let mut current_time = *ts_vals.first().context("Impossible de lire le premier timestamp")?;
    let last_timestamp = *ts_vals.last().context("Impossible de lire le dernier timestamp")?;
    if last_timestamp <= current_time { return Ok(data.clone()); }
    expected_timestamps.push(current_time);

    let mut pattern_pos = 0;
    let max_points: usize = 2_000_000; // garde-fou contre expansions énormes
    while current_time < last_timestamp {
        let step = pattern[pattern_pos];
        // step > 0 garanti par validation
        current_time = current_time.saturating_add(step.saturating_mul(1_000_000));
        expected_timestamps.push(current_time);
        if expected_timestamps.len() > max_points {
            anyhow::bail!("Le pattern génère trop de points (> {})", max_points);
        }
        pattern_pos = (pattern_pos + 1) % pattern.len();
    }

    // Créer un nouveau DataFrame avec tous les timestamps attendus (en Datetime µs)
    let expected_ts_series = Series::new("TIMESTAMP", expected_timestamps.clone())
        .cast(&DataType::Datetime(TimeUnit::Microseconds, None))?;
    let mut new_df = DataFrame::new(vec![expected_ts_series])?;

    // Chunked des timestamps originaux pour interpolation (polars 0.41)
    let ts_series = Series::new("ts", ts_vals.clone())
        .cast(&DataType::Datetime(TimeUnit::Microseconds, None))?;
    let ts_chunked = ts_series.datetime()?;

    // Pour chaque colonne (sauf TIMESTAMP), interpoler les valeurs
    for col_name in data.get_column_names() {
        if col_name == "TIMESTAMP" {
            continue;
        }

        let col = data.column(col_name)?;

        if col.dtype().is_numeric() {
            // Convertir en f64 avant interpolation (gère Int64, etc.)
            let cf = if col.dtype() == &DataType::Float64 {
                col.clone()
            } else {
                col.cast(&DataType::Float64)?
            };
            let interpolated = interpolate_column(
                ts_chunked,
                &cf.f64()?.clone(),
                &expected_timestamps,
            )?;
            new_df.with_column(Series::new(col_name, interpolated))?;
        } else {
            // Colonnes non numériques: remplir avec None
            let nulls = vec![None::<f64>; expected_timestamps.len()];
            new_df.with_column(Series::new(col_name, nulls))?;
        }
    }

    Ok(new_df)
}

/// Interpole linéairement les valeurs pour les timestamps manquants
pub(crate) fn interpolate_column(
    original_timestamps: &DatetimeChunked,
    original_values: &Float64Chunked,
    target_timestamps: &[i64],
) -> Result<Vec<Option<f64>>> {
    let mut result = Vec::with_capacity(target_timestamps.len());
    
    let orig_ts: Vec<i64> = original_timestamps.into_iter().filter_map(|x| x).collect();
    let orig_vals: Vec<f64> = original_values.into_iter().filter_map(|x| x).collect();
    
    if orig_ts.is_empty() || orig_vals.is_empty() {
        return Ok(vec![None; target_timestamps.len()]);
    }

    for &target_ts in target_timestamps {
        // Trouver les deux points encadrants
        let mut lower_idx = None;
        let mut upper_idx = None;
        
        for (i, &ts) in orig_ts.iter().enumerate() {
            if ts == target_ts {
                result.push(Some(orig_vals[i]));
                lower_idx = Some(i);
                break;
            } else if ts < target_ts {
                lower_idx = Some(i);
            } else if ts > target_ts && upper_idx.is_none() {
                upper_idx = Some(i);
                break;
            }
        }
        
        // Si on a déjà trouvé une valeur exacte, continuer
        if lower_idx.is_some() && orig_ts[lower_idx.unwrap()] == target_ts {
            continue;
        }
        
        // Interpolation linéaire
        match (lower_idx, upper_idx) {
            (Some(l), Some(u)) => {
                let t0 = orig_ts[l] as f64;
                let t1 = orig_ts[u] as f64;
                let v0 = orig_vals[l];
                let v1 = orig_vals[u];
                let t = target_ts as f64;
                
                let interpolated = v0 + (v1 - v0) * (t - t0) / (t1 - t0);
                result.push(Some(interpolated));
            }
            (Some(l), None) => {
                // Extrapolation en avant (utiliser la dernière valeur)
                result.push(Some(orig_vals[l]));
            }
            (None, Some(u)) => {
                // Extrapolation en arrière (utiliser la première valeur)
                result.push(Some(orig_vals[u]));
            }
            (None, None) => {
                result.push(None);
            }
        }
    }

    Ok(result)
}

/// Convertit un timestamp en format lisible
#[allow(dead_code)]
pub fn format_timestamp(timestamp: i64) -> String {
    let dt = DateTime::<Utc>::from_timestamp(timestamp / 1_000_000, 0)
        .unwrap_or_default();
    dt.format("%Y-%m-%d %H:%M:%S").to_string()
}

/// Parse une chaîne de caractères en timestamp
#[allow(dead_code)]
pub fn parse_timestamp(s: &str, format: &str) -> Result<i64> {
    let dt = NaiveDateTime::parse_from_str(s, format)
        .context("Erreur de parsing du timestamp")?;
    Ok(dt.and_utc().timestamp() * 1_000_000)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_check_timestamp_pattern() {
        let pattern = vec![30, 30, 60];
        
        let timestamps = vec![
            0i64,
            30_000_000,
            60_000_000,
            120_000_000,
        ];
        
        let df = DataFrame::new(vec![
            Series::new("TIMESTAMP", timestamps),
        ])
        .unwrap();
        
        let result = check_timestamp_pattern(&df, &pattern).unwrap();
        assert!(result.is_valid);
    }

    #[test]
    fn test_interpolate() {
        let orig_ts = vec![0i64, 100_000_000];
        let orig_vals = vec![10.0, 20.0];
        let target_ts = vec![0i64, 50_000_000, 100_000_000];
        
        let ts_chunked = DatetimeChunked::from_slice("ts", &orig_ts);
        let vals_chunked = Float64Chunked::from_slice("vals", &orig_vals);
        
        let result = interpolate_column(&ts_chunked, &vals_chunked, &target_ts).unwrap();
        
        assert_eq!(result.len(), 3);
        assert_eq!(result[0], Some(10.0));
        assert!((result[1].unwrap() - 15.0).abs() < 0.01);
        assert_eq!(result[2], Some(20.0));
    }
}
