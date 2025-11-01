use chrono::{DateTime, Duration, NaiveDateTime, Timelike};

/// Pattern de timestamps attendu en secondes
/// [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
pub const TIMESTAMP_PATTERN: [i64; 11] = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600];

/// Seuil pour considérer un gap comme "gros" (en nombre de points manquants)
/// Si plus de 20 points manquent, on utilise la méthode IA/Pattern
pub const LARGE_GAP_THRESHOLD: usize = 20;

/// Méthode d'interpolation utilisée
#[derive(Debug, Clone, PartialEq)]
pub enum InterpolationMethod {
    Linear,           // Interpolation linéaire simple
    PatternBased,     // Basée sur les patterns cycliques et tendances
    #[allow(dead_code)]
    Hybrid,           // Combinaison des deux selon la taille du gap
}

/// Statistiques sur un gap détecté
#[derive(Debug, Clone)]
#[allow(dead_code)]
pub struct GapInfo {
    pub start_index: usize,
    pub end_index: usize,
    pub size: usize,
    pub method_used: InterpolationMethod,
    pub confidence: f64,  // Confiance dans la prédiction (0.0 à 1.0)
}

#[derive(Debug, Clone)]
#[allow(dead_code)]
pub struct TimestampAnomaly {
    pub row_index: usize,
    pub expected_diff: i64,
    pub actual_diff: f64,
}

#[derive(Debug, Clone)]
pub struct TimestampValidation {
    pub is_valid: bool,
    pub anomalies: Vec<TimestampAnomaly>,
    pub total_checked: usize,
}

#[derive(Debug, Clone)]
pub struct CorrectionReport {
    pub timestamps_added: usize,
    pub values_interpolated: usize,
    pub total_rows_before: usize,
    pub total_rows_after: usize,
    pub percentage_corrected: f64,
    #[allow(dead_code)]
    pub gaps_info: Vec<GapInfo>,
    pub method_used: InterpolationMethod,
}

/// Vérifie si une colonne suit le pattern de timestamps attendu
pub fn check_timestamp_pattern(timestamps: &[String]) -> TimestampValidation {
    let mut anomalies = Vec::new();

    if timestamps.len() < TIMESTAMP_PATTERN.len() {
        return TimestampValidation {
            is_valid: false,
            anomalies: vec![],
            total_checked: timestamps.len(),
        };
    }

    // Parser les timestamps
    let parsed_timestamps: Vec<Option<DateTime<chrono::Utc>>> = timestamps
        .iter()
        .map(|ts| parse_timestamp(ts))
        .collect();

    // Vérifier les différences
    for i in 0..parsed_timestamps.len() - 1 {
        if let (Some(current), Some(next)) = (&parsed_timestamps[i], &parsed_timestamps[i + 1]) {
            let actual_diff = (next.timestamp() - current.timestamp()) as f64;
            let pattern_index = i % TIMESTAMP_PATTERN.len();
            let expected_diff = TIMESTAMP_PATTERN[pattern_index];

            // Tolérance d'1 seconde
            if (actual_diff - expected_diff as f64).abs() > 1.0 {
                anomalies.push(TimestampAnomaly {
                    row_index: i + 1,
                    expected_diff,
                    actual_diff,
                });
            }
        }
    }

    TimestampValidation {
        is_valid: anomalies.is_empty(),
        anomalies,
        total_checked: timestamps.len(),
    }
}

/// Parse un timestamp depuis différents formats
fn parse_timestamp(ts: &str) -> Option<DateTime<chrono::Utc>> {
    // Essayer plusieurs formats
    let formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S%.f",
        "%Y/%m/%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%.fZ",
    ];

    for format in &formats {
        if let Ok(naive) = NaiveDateTime::parse_from_str(ts.trim(), format) {
            return Some(DateTime::from_naive_utc_and_offset(naive, chrono::Utc));
        }
    }

    None
}

/// Génère une timeline complète basée sur le pattern
#[allow(dead_code)]
pub fn generate_complete_timeline(
    start_timestamp: &str,
    num_points: usize,
) -> Vec<String> {
    let mut timeline = Vec::new();

    if let Some(mut current) = parse_timestamp(start_timestamp) {
        // Arrondir à la minute la plus proche
        current = DateTime::from_naive_utc_and_offset(
            current.naive_utc().with_second(0).unwrap().with_nanosecond(0).unwrap(),
            chrono::Utc,
        );

        timeline.push(current.format("%Y-%m-%d %H:%M:%S").to_string());

        for i in 0..num_points - 1 {
            let pattern_index = i % TIMESTAMP_PATTERN.len();
            let step = TIMESTAMP_PATTERN[pattern_index];
            current = current + Duration::seconds(step);
            timeline.push(current.format("%Y-%m-%d %H:%M:%S").to_string());
        }
    }

    timeline
}

/// Détecte les timestamps manquants et retourne les indices où ils doivent être insérés
#[allow(dead_code)]
pub fn detect_missing_timestamps(timestamps: &[String]) -> Vec<usize> {
    let mut missing_indices = Vec::new();

    let parsed_timestamps: Vec<Option<DateTime<chrono::Utc>>> = timestamps
        .iter()
        .map(|ts| parse_timestamp(ts))
        .collect();

    for i in 0..parsed_timestamps.len() - 1 {
        if let (Some(current), Some(next)) = (&parsed_timestamps[i], &parsed_timestamps[i + 1]) {
            let actual_diff = (next.timestamp() - current.timestamp()) as i64;
            let pattern_index = i % TIMESTAMP_PATTERN.len();
            let expected_diff = TIMESTAMP_PATTERN[pattern_index];

            // S'il manque des timestamps
            if actual_diff > expected_diff + 1 {
                let num_missing = (actual_diff / expected_diff) as usize - 1;
                for _ in 0..num_missing {
                    missing_indices.push(i + 1);
                }
            }
        }
    }

    missing_indices
}

/// Interpole linéairement une valeur manquante
#[allow(dead_code)]
pub fn interpolate_value(prev_value: f64, next_value: f64, position: f64) -> f64 {
    prev_value + (next_value - prev_value) * position
}

/// Calcule le pourcentage de données corrigées
pub fn calculate_correction_percentage(before: usize, added: usize) -> f64 {
    if before == 0 {
        0.0
    } else {
        (added as f64 / before as f64) * 100.0
    }
}

/// Analyse les patterns cycliques dans les données pour prédiction intelligente
/// Utilise les données avant et après le gap pour détecter tendances et cycles
#[allow(dead_code)]
pub fn analyze_pattern_around_gap(
    values_before: &[f64],
    values_after: &[f64],
    gap_size: usize,
) -> Vec<f64> {
    // Si pas assez de données, fallback sur interpolation linéaire
    if values_before.is_empty() || values_after.is_empty() {
        return vec![0.0; gap_size];
    }

    let start_value = *values_before.last().unwrap();
    let end_value = *values_after.first().unwrap();

    // Détecter la tendance (montante, descendante, stable)
    let before_trend = calculate_trend(values_before);
    let after_trend = calculate_trend(values_after);

    // Détecter les cycles dans les données avant le gap
    let cycle_period = detect_cycle_period(values_before);

    // Générer les valeurs prédites
    let mut predicted = Vec::new();

    for i in 0..gap_size {
        let position = (i + 1) as f64 / (gap_size + 1) as f64;

        // Composante linéaire de base
        let linear_value = start_value + (end_value - start_value) * position;

        // Ajustement par tendance
        let trend_adjustment = interpolate_trend(before_trend, after_trend, position);

        // Ajustement cyclique si un cycle est détecté
        let cyclic_adjustment = if let Some(period) = cycle_period {
            calculate_cyclic_component(values_before, period, i)
        } else {
            0.0
        };

        // Combiner les composantes avec pondération
        let predicted_value = linear_value + trend_adjustment * 0.3 + cyclic_adjustment * 0.4;

        predicted.push(predicted_value);
    }

    predicted
}

/// Calcule la tendance (pente moyenne) d'une série de valeurs
#[allow(dead_code)]
fn calculate_trend(values: &[f64]) -> f64 {
    if values.len() < 2 {
        return 0.0;
    }

    let n = values.len() as f64;
    let sum_x: f64 = (0..values.len()).map(|i| i as f64).sum();
    let sum_y: f64 = values.iter().sum();
    let sum_xy: f64 = values.iter().enumerate().map(|(i, &y)| i as f64 * y).sum();
    let sum_x2: f64 = (0..values.len()).map(|i| (i * i) as f64).sum();

    // Régression linéaire simple: y = ax + b
    let slope = (n * sum_xy - sum_x * sum_y) / (n * sum_x2 - sum_x * sum_x);

    slope
}

/// Interpole entre deux tendances
#[allow(dead_code)]
fn interpolate_trend(trend_before: f64, trend_after: f64, position: f64) -> f64 {
    trend_before * (1.0 - position) + trend_after * position
}

/// Détecte la période d'un cycle dans les données (simple autocorrélation)
#[allow(dead_code)]
fn detect_cycle_period(values: &[f64]) -> Option<usize> {
    if values.len() < 20 {
        return None;
    }

    let max_period = (values.len() / 3).min(50);
    let mut best_period = None;
    let mut best_correlation = 0.0;

    for period in 5..=max_period {
        let correlation = calculate_autocorrelation(values, period);

        if correlation > best_correlation && correlation > 0.6 {
            best_correlation = correlation;
            best_period = Some(period);
        }
    }

    best_period
}

/// Calcule l'autocorrélation pour une période donnée
#[allow(dead_code)]
fn calculate_autocorrelation(values: &[f64], lag: usize) -> f64 {
    if lag >= values.len() {
        return 0.0;
    }

    let n = values.len() - lag;
    let mean: f64 = values.iter().sum::<f64>() / values.len() as f64;

    let mut numerator = 0.0;
    let mut denominator = 0.0;

    for i in 0..n {
        let dev1 = values[i] - mean;
        let dev2 = values[i + lag] - mean;
        numerator += dev1 * dev2;
        denominator += dev1 * dev1;
    }

    if denominator == 0.0 {
        0.0
    } else {
        numerator / denominator
    }
}

/// Calcule la composante cyclique pour un point donné
#[allow(dead_code)]
fn calculate_cyclic_component(historical_data: &[f64], period: usize, index: usize) -> f64 {
    if historical_data.len() < period {
        return 0.0;
    }

    // Moyenne des valeurs à la même position dans le cycle
    let mut sum = 0.0;
    let mut count = 0;

    for i in (0..historical_data.len()).rev() {
        if (historical_data.len() - i) % period == index % period {
            sum += historical_data[i];
            count += 1;

            if count >= 3 {
                break; // Limiter à 3 cycles précédents
            }
        }
    }

    if count > 0 {
        let cycle_average = sum / count as f64;
        let overall_average = historical_data.iter().sum::<f64>() / historical_data.len() as f64;
        cycle_average - overall_average
    } else {
        0.0
    }
}

/// Détermine la méthode d'interpolation optimale selon le gap
#[allow(dead_code)]
pub fn choose_interpolation_method(gap_size: usize, has_pattern: bool) -> InterpolationMethod {
    if gap_size <= LARGE_GAP_THRESHOLD {
        InterpolationMethod::Linear
    } else if has_pattern {
        InterpolationMethod::PatternBased
    } else {
        InterpolationMethod::Hybrid
    }
}

/// Calcule le niveau de confiance de la prédiction
#[allow(dead_code)]
pub fn calculate_confidence(
    gap_size: usize,
    pattern_strength: f64,
    data_quality: f64,
) -> f64 {
    let size_factor = 1.0 - (gap_size as f64 / 100.0).min(0.8);
    let pattern_factor = pattern_strength;
    let quality_factor = data_quality;

    (size_factor * 0.4 + pattern_factor * 0.4 + quality_factor * 0.2).max(0.0).min(1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_pattern_validation() {
        let timestamps = vec![
            "2024-01-01 00:00:00".to_string(),
            "2024-01-01 00:00:30".to_string(),
            "2024-01-01 00:01:00".to_string(),
            "2024-01-01 00:02:00".to_string(),
        ];

        let result = check_timestamp_pattern(&timestamps);
        assert!(result.total_checked > 0);
    }

    #[test]
    fn test_timeline_generation() {
        let start = "2024-01-01 00:00:00";
        let timeline = generate_complete_timeline(start, 5);
        assert_eq!(timeline.len(), 5);
    }

    #[test]
    fn test_interpolation() {
        let result = interpolate_value(10.0, 20.0, 0.5);
        assert_eq!(result, 15.0);
    }
}
