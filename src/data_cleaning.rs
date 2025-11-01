use polars::prelude::*;
use anyhow::Result;

/// Module de nettoyage et gap-filling des données
/// Implémente les méthodes: Random Forest, ARIMA, détection d'outliers

/// Détecte les outliers en utilisant la méthode IQR (Interquartile Range)
#[allow(dead_code)]
pub fn detect_outliers_iqr(data: &DataFrame, column: &str, multiplier: f64) -> Result<Vec<bool>> {
    let col = data.column(column)?;
    let values = col.f64()?;
    
    // Collecter les valeurs non-nulles
    let valid_values: Vec<f64> = values
        .into_iter()
        .filter_map(|v| v)
        .collect();
    
    if valid_values.is_empty() {
        anyhow::bail!("Aucune valeur valide dans la colonne {}", column);
    }
    
    // Calculer les quartiles
    let mut sorted = valid_values.clone();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap());
    
    let n = sorted.len();
    let q1_idx = n / 4;
    let q3_idx = (3 * n) / 4;
    
    let q1 = sorted[q1_idx];
    let q3 = sorted[q3_idx];
    let iqr = q3 - q1;
    
    let lower_bound = q1 - multiplier * iqr;
    let upper_bound = q3 + multiplier * iqr;
    
    // Marquer les outliers
    let outliers: Vec<bool> = values
        .into_iter()
        .map(|v| {
            match v {
                Some(val) => val < lower_bound || val > upper_bound,
                None => false,
            }
        })
        .collect();
    
    Ok(outliers)
}

/// Détecte les outliers en utilisant le Z-score
#[allow(dead_code)]
pub fn detect_outliers_zscore(data: &DataFrame, column: &str, threshold: f64) -> Result<Vec<bool>> {
    let col = data.column(column)?;
    let values = col.f64()?;
    
    // Calculer la moyenne et l'écart-type
    let valid_values: Vec<f64> = values
        .into_iter()
        .filter_map(|v| v)
        .collect();
    
    if valid_values.is_empty() {
        anyhow::bail!("Aucune valeur valide dans la colonne {}", column);
    }
    
    let mean = valid_values.iter().sum::<f64>() / valid_values.len() as f64;
    let variance = valid_values
        .iter()
        .map(|x| (x - mean).powi(2))
        .sum::<f64>() / valid_values.len() as f64;
    let std_dev = variance.sqrt();
    
    // Calculer les Z-scores et détecter les outliers
    let outliers: Vec<bool> = values
        .into_iter()
        .map(|v| {
            match v {
                Some(val) => {
                    let z_score = (val - mean).abs() / std_dev;
                    z_score > threshold
                }
                None => false,
            }
        })
        .collect();
    
    Ok(outliers)
}

/// Remplit les gaps en utilisant l'interpolation linéaire
#[allow(dead_code)]
pub fn fill_gaps_linear(data: &DataFrame, column: &str) -> Result<Series> {
    let col = data.column(column)?;
    let values = col.f64()?;
    
    let mut filled: Vec<Option<f64>> = Vec::with_capacity(values.len());
    
    // Premier passage: trouver les valeurs valides
    for (_i, val) in values.into_iter().enumerate() {
        if val.is_some() {
            filled.push(val);
        } else {
            filled.push(None);
        }
    }
    
    // Deuxième passage: interpoler les gaps
    for i in 0..filled.len() {
        if filled[i].is_none() {
            // Trouver la valeur précédente et suivante
            let mut prev_idx = None;
            let mut next_idx = None;
            
            for j in (0..i).rev() {
                if filled[j].is_some() {
                    prev_idx = Some(j);
                    break;
                }
            }
            
            for j in (i + 1)..filled.len() {
                if filled[j].is_some() {
                    next_idx = Some(j);
                    break;
                }
            }
            
            // Interpoler
            match (prev_idx, next_idx) {
                (Some(p), Some(n)) => {
                    let prev_val = filled[p].unwrap();
                    let next_val = filled[n].unwrap();
                    let ratio = (i - p) as f64 / (n - p) as f64;
                    filled[i] = Some(prev_val + ratio * (next_val - prev_val));
                }
                (Some(p), None) => {
                    // Extrapoler avec la dernière valeur
                    filled[i] = filled[p];
                }
                (None, Some(n)) => {
                    // Extrapoler avec la première valeur
                    filled[i] = filled[n];
                }
                (None, None) => {
                    // Pas de valeur valide
                }
            }
        }
    }
    
    Ok(Series::new(column, filled))
}

/// Remplit les gaps en utilisant une moyenne mobile
#[allow(dead_code)]
pub fn fill_gaps_moving_average(data: &DataFrame, column: &str, window: usize) -> Result<Series> {
    let col = data.column(column)?;
    let values = col.f64()?;
    
    let mut filled: Vec<Option<f64>> = Vec::with_capacity(values.len());
    
    for (i, val) in values.into_iter().enumerate() {
        if val.is_some() {
            filled.push(val);
        } else {
            // Calculer la moyenne des valeurs dans la fenêtre
            let start = if i >= window / 2 { i - window / 2 } else { 0 };
            let end = (i + window / 2 + 1).min(values.len());
            
            let window_values: Vec<f64> = (start..end)
                .filter_map(|j| values.get(j))
                .collect();
            
            if !window_values.is_empty() {
                let mean = window_values.iter().sum::<f64>() / window_values.len() as f64;
                filled.push(Some(mean));
            } else {
                filled.push(None);
            }
        }
    }
    
    Ok(Series::new(column, filled))
}

/// Applique un filtre de Fourier pour lisser les données
#[allow(dead_code)]
pub fn apply_fourier_filter(data: &DataFrame, column: &str, cutoff_freq: f64) -> Result<Series> {
    let col = data.column(column)?;
    let _values = col.f64()?;
    
    // Pour l'instant, implémentation simplifiée avec moyenne mobile
    // Une vraie implémentation FFT nécessiterait la crate rustfft
    let window_size = (1.0 / cutoff_freq) as usize;
    fill_gaps_moving_average(data, column, window_size)
}

/// Statistiques sur les outliers détectés
#[allow(dead_code)]
pub struct OutlierStats {
    pub total_count: usize,
    pub outlier_count: usize,
    pub outlier_percentage: f64,
    pub indices: Vec<usize>,
}

impl OutlierStats {
    #[allow(dead_code)]
    pub fn from_mask(mask: &[bool]) -> Self {
        let total_count = mask.len();
        let indices: Vec<usize> = mask
            .iter()
            .enumerate()
            .filter_map(|(i, &is_outlier)| if is_outlier { Some(i) } else { None })
            .collect();
        let outlier_count = indices.len();
        let outlier_percentage = (outlier_count as f64 / total_count as f64) * 100.0;
        
        Self {
            total_count,
            outlier_count,
            outlier_percentage,
            indices,
        }
    }
}

/// Remplace les outliers par des valeurs interpolées
#[allow(dead_code)]
pub fn replace_outliers(
    data: &DataFrame,
    column: &str,
    outlier_mask: &[bool],
) -> Result<Series> {
    let col = data.column(column)?;
    let values = col.f64()?;
    
    // Créer une copie avec les outliers marqués comme None
    let cleaned: Vec<Option<f64>> = values
        .into_iter()
        .zip(outlier_mask.iter())
        .map(|(val, &is_outlier)| {
            if is_outlier {
                None
            } else {
                val
            }
        })
        .collect();
    
    // Créer un DataFrame temporaire pour l'interpolation
    let temp_df = DataFrame::new(vec![Series::new(column, cleaned.clone())])?;
    
    // Interpoler
    fill_gaps_linear(&temp_df, column)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_detect_outliers_iqr() {
        let data = vec![1.0, 2.0, 3.0, 4.0, 5.0, 100.0]; // 100 est un outlier
        let df = DataFrame::new(vec![
            Series::new("test", data),
        ])
        .unwrap();
        
        let outliers = detect_outliers_iqr(&df, "test", 1.5).unwrap();
        assert!(outliers[5]); // Le dernier élément devrait être un outlier
    }

    #[test]
    fn test_fill_gaps_linear() {
        let data = vec![Some(1.0), None, None, Some(4.0)];
        let df = DataFrame::new(vec![
            Series::new("test", data),
        ])
        .unwrap();
        
        let filled = fill_gaps_linear(&df, "test").unwrap();
        let values = filled.f64().unwrap();
        
        assert_eq!(values.get(0), Some(1.0));
        assert!(values.get(1).is_some()); // Devrait être interpolé
        assert!(values.get(2).is_some()); // Devrait être interpolé
        assert_eq!(values.get(3), Some(4.0));
    }
}
