use polars::prelude::*;
use anyhow::{Result, Context};
use chrono::{Timelike, Duration};
use std::collections::HashMap;
use crate::types::TmMethod;

/// Pattern cyclique des intervalles de temps entre mesures (en secondes)
#[allow(dead_code)]
pub const TIMESTAMP_PATTERN: [i64; 11] = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600];

/// Calcule le Tslope pour les capteurs TC et SF
/// 
/// Méthode par fenêtres de 30 minutes:
/// - Pour chaque fenêtre [t, t+30min):
///   - Trouve la valeur exacte à t
///   - Trouve la valeur exacte à t+20min  
///   - Calcule: Tslope = (v_end - v_start) / 1200 secondes
///   - Applique ce Tslope à tous les points de la fenêtre
pub fn calculate_tslope(data: &DataFrame) -> Result<DataFrame> {
    // Vérifier la présence de la colonne TIMESTAMP
    if !data.get_column_names().contains(&"TIMESTAMP") {
        anyhow::bail!("La colonne TIMESTAMP est requise");
    }

    // Identifier uniquement les colonnes TC (température) et SF (sap flow)
    let sf_cols: Vec<String> = data
        .get_column_names()
        .iter()
        .filter(|col| {
            let col_upper = col.to_uppercase();
            (col_upper.starts_with("TC_") || col_upper.starts_with("SF_")) &&
            data.column(col).ok().and_then(|c| c.f64().ok()).is_some()
        })
        .map(|s| s.to_string())
        .collect();

    if sf_cols.is_empty() {
        anyhow::bail!("Aucune colonne TC_ ou SF_ trouvée pour le calcul du Tslope");
    }

    // Extraire/normaliser les timestamps en Datetime(µs)
    let timestamp_col = data.column("TIMESTAMP")?;
    let ts_series = match timestamp_col.dtype() {
        DataType::Datetime(_, _) => timestamp_col.clone(),
        DataType::Int64 => timestamp_col.cast(&DataType::Datetime(TimeUnit::Microseconds, None))?,
        _ => anyhow::bail!("TIMESTAMP doit être Datetime ou Int64 (µs)"),
    };
    let timestamps = ts_series.datetime()?;
    
    // Convertir les timestamps en chrono DateTime pour manipulation
    let datetime_values: Vec<chrono::DateTime<chrono::Utc>> = timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    if datetime_values.is_empty() {
        anyhow::bail!("Aucun timestamp valide trouvé");
    }
    
    let mut result_data: Vec<Series> = Vec::new();
    result_data.push(ts_series.clone());

    // Calculer Tslope pour chaque colonne TC/SF
    for sf_col in &sf_cols {
        let col = data.column(sf_col)?;
        let values = col.f64()?;
        
        let mut tslope_values: Vec<Option<f64>> = vec![None; data.height()];
        
        // Diviser en fenêtres de 30 minutes
        let start_time = datetime_values[0];
        let end_time = datetime_values[datetime_values.len() - 1];
        
        // Arrondir au multiple de 30 minutes supérieur
        let ceil_30 = |dt: chrono::DateTime<chrono::Utc>| -> chrono::DateTime<chrono::Utc> {
            let mins = dt.minute() as i64;
            let add = if mins % 30 == 0 && dt.second() == 0 { 0 } else { 30 - (mins % 30) };
            dt + Duration::minutes(add)
        };
        
        let mut window_start = start_time;
        let end_ceil = ceil_30(end_time);
        
        while window_start <= end_ceil {
            let window_end = window_start + Duration::minutes(30);
            let t_20min = window_start + Duration::minutes(20);
            
            // Trouver les valeurs exactes aux timestamps
            let mut val_start: Option<f64> = None;
            let mut val_20min: Option<f64> = None;
            
            for (idx, dt) in datetime_values.iter().enumerate() {
                if *dt == window_start {
                    val_start = values.get(idx);
                }
                if *dt == t_20min {
                    val_20min = values.get(idx);
                }
            }
            
            // Si on a les deux valeurs, calculer le Tslope
            if let (Some(v_start), Some(v_20)) = (val_start, val_20min) {
                let slope = (v_20 - v_start) / 1200.0;
                
                // Appliquer ce Tslope à tous les points dans la fenêtre [window_start, window_end)
                for (idx, dt) in datetime_values.iter().enumerate() {
                    if *dt >= window_start && *dt < window_end {
                        tslope_values[idx] = Some(slope);
                    }
                }
            }
            
            window_start = window_end;
        }
        
        let tslope_series = Series::new(
            &format!("Tslope_{}", sf_col),
            tslope_values,
        );
        result_data.push(tslope_series);
    }

    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Tslope")
}

/// Calcule la baseline en utilisant les valeurs Tslope et le pattern de timestep
/// La baseline est calculée comme : baseline_précédente + (tslope * timestep)
/// Aux points 300s (2ème occurrence) et 600s, on copie la valeur SF directement
pub fn calculate_baseline(
    data: &DataFrame,
    tslope_data: &DataFrame,
    pattern: &[i64],
) -> Result<DataFrame> {
    // Vérifier les colonnes requises
    if !data.get_column_names().contains(&"TIMESTAMP") {
        anyhow::bail!("La colonne TIMESTAMP est requise");
    }

    // Identifier les colonnes SF_
    let sf_cols: Vec<String> = data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("SF_"))
        .map(|s| s.to_string())
        .collect();

    if sf_cols.is_empty() {
        anyhow::bail!("Aucune colonne SF_ trouvée");
    }

    let mut result_data: Vec<Series> = Vec::new();
    // TIMESTAMP normalisé en Datetime(µs)
    let ts_in = data.column("TIMESTAMP")?;
    let ts_series = match ts_in.dtype() {
        DataType::Datetime(_, _) => ts_in.clone(),
        DataType::Int64 => ts_in.cast(&DataType::Datetime(TimeUnit::Microseconds, None))?,
        _ => anyhow::bail!("TIMESTAMP doit être Datetime ou Int64 (µs)"),
    };
    result_data.push(ts_series.clone());

    // Calculer la baseline pour chaque colonne SF_
    for sf_col in &sf_cols {
        let sf_values = data.column(sf_col)?.f64()?;
        let tslope_col_name = format!("Tslope_{}", sf_col);
        let tslope_values = tslope_data.column(&tslope_col_name)?.f64()?;
        
        let mut baseline_values: Vec<Option<f64>> = vec![None; data.height()];
        
        // La première valeur est toujours la valeur SF
        baseline_values[0] = sf_values.get(0);
        
        let mut pattern_pos = 0;
        let mut count_300_in_cycle = 0;
        
        for i in 1..data.height() {
            let current_timestep = pattern[pattern_pos];
            
            // Décision de réinitialisation
            let should_reinit = match current_timestep {
                600 => {
                    count_300_in_cycle = 0;
                    true
                }
                300 => {
                    count_300_in_cycle += 1;
                    if count_300_in_cycle == 2 {
                        count_300_in_cycle = 0;
                        true
                    } else {
                        false
                    }
                }
                _ => false,
            };
            
            if should_reinit {
                // Réinitialisation: copier la valeur SF brute
                baseline_values[i] = sf_values.get(i);
            } else {
                // Calculer: baseline_précédente + (tslope * timestep)
                if let (Some(prev_baseline), Some(tslope)) = 
                    (baseline_values[i - 1], tslope_values.get(i)) {
                    baseline_values[i] = Some(prev_baseline + (tslope * current_timestep as f64));
                }
            }
            
            // Avancer dans le pattern (cyclique)
            pattern_pos = (pattern_pos + 1) % pattern.len();
        }
        
        let baseline_series = Series::new(
            &format!("Baseline_{}", &sf_col[3..]),
            baseline_values,
        );
        result_data.push(baseline_series);
    }

    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Baseline")
}

/// Calcule Delta-T comme la différence entre SF et Baseline
pub fn calculate_delta_t(data: &DataFrame, baseline_data: &DataFrame) -> Result<DataFrame> {
    let mut result_data: Vec<Series> = Vec::new();
    // TIMESTAMP normalisé en Datetime(µs)
    let ts_in = data.column("TIMESTAMP")?;
    let ts_series = match ts_in.dtype() {
        DataType::Datetime(_, _) => ts_in.clone(),
        DataType::Int64 => ts_in.cast(&DataType::Datetime(TimeUnit::Microseconds, None))?,
        _ => anyhow::bail!("TIMESTAMP doit être Datetime ou Int64 (µs)"),
    };
    result_data.push(ts_series.clone());

    // Identifier les colonnes SF_
    let sf_cols: Vec<String> = data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("SF_"))
        .map(|s| s.to_string())
        .collect();

    for sf_col in &sf_cols {
        let sf_values = data.column(sf_col)?.f64()?;
        let baseline_col_name = format!("Baseline_{}", &sf_col[3..]);
        let baseline_values = baseline_data.column(&baseline_col_name)?.f64()?;
        
        let delta_t_values: Vec<Option<f64>> = (0..data.height())
            .map(|i| {
                match (sf_values.get(i), baseline_values.get(i)) {
                    (Some(sf), Some(baseline)) => Some(sf - baseline),
                    _ => None,
                }
            })
            .collect();
        
        let delta_t_series = Series::new(
            &format!("DeltaT_{}", &sf_col[3..]),
            delta_t_values,
        );
        result_data.push(delta_t_series);
    }

    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Delta-T")
}

/// Crée un DataFrame T30 à partir des données Delta-T
/// Filtre les lignes où le timestep est de 30 secondes
#[allow(dead_code)]
pub fn create_t30_dataframe(delta_t_data: &DataFrame, pattern: &[i64]) -> Result<DataFrame> {
    let mut mask = vec![false; delta_t_data.height()];
    
    let mut pattern_pos = 0;
    for i in 0..delta_t_data.height() {
        if pattern[pattern_pos] == 30 {
            mask[i] = true;
        }
        pattern_pos = (pattern_pos + 1) % pattern.len();
    }
    
    let mask_series = BooleanChunked::from_slice("mask", &mask);
    delta_t_data.filter(&mask_series).context("Erreur lors de la création du DataFrame T30")
}

/// Crée un DataFrame T600 à partir des données Delta-T
/// Filtre les lignes où les timestamps sont à l'heure pile (0 min) ou demi-heure (30 min)
pub fn create_t600_dataframe(delta_t_data: &DataFrame, _pattern: &[i64]) -> Result<DataFrame> {
    // Extraire les timestamps
    let timestamp_col = delta_t_data.column("TIMESTAMP")?;
    let timestamps = timestamp_col.datetime()?;
    
    // Convertir en DateTime pour vérifier les minutes
    let mut mask = vec![false; delta_t_data.height()];
    
    for i in 0..delta_t_data.height() {
        if let Some(ts) = timestamps.get(i) {
            let secs = ts / 1_000_000;
            let nsecs = ((ts % 1_000_000) * 1000) as u32;
            if let Some(dt) = chrono::DateTime::<chrono::Utc>::from_timestamp(secs, nsecs) {
                let minute = dt.minute();
                let second = dt.second();
                
                // Garder uniquement les timestamps à 0 ou 30 minutes, 0 seconde
                if (minute == 0 || minute == 30) && second == 0 {
                    mask[i] = true;
                }
            }
        }
    }
    
    let mask_series = BooleanChunked::from_slice("mask", &mask);
    let filtered_df = delta_t_data.filter(&mask_series).context("Erreur lors du filtrage T600")?;
    
    // Renommer les colonnes DeltaT_ en T600_
    let mut result_data: Vec<Series> = Vec::new();
    
    for col_name in filtered_df.get_column_names() {
        let col = filtered_df.column(col_name)?;
        
        if col_name.starts_with("DeltaT_") {
            // Renommer DeltaT_ en T600_
            let new_name = col_name.replace("DeltaT_", "T600_");
            result_data.push(col.clone().with_name(&new_name));
        } else {
            // Garder le nom original (TIMESTAMP, etc.)
            result_data.push(col.clone());
        }
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame T600")
}

/// Calcule le flux de sève selon la méthode Do
#[allow(dead_code)]
pub fn calculate_do_sap_flow(
    t600_data: &DataFrame,
    sap_flow_constant: f64,
    dt_max_method: &str,
    _vpd_threshold: f64,
    _solar_threshold: f64,
    _max_days: i32,
    _zero_start: i32,
    _zero_end: i32,
) -> Result<DataFrame> {
    // Identifier les colonnes DeltaT_
    let delta_t_cols: Vec<String> = t600_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("DeltaT_"))
        .map(|s| s.to_string())
        .collect();

    if delta_t_cols.is_empty() {
        anyhow::bail!("Aucune colonne DeltaT_ trouvée");
    }

    let mut result_data: Vec<Series> = Vec::new();
    
    // Ajouter la colonne TIMESTAMP
    result_data.push(t600_data.column("TIMESTAMP")?.clone());

    // Calculer le flux de sève pour chaque colonne DeltaT_
    for delta_t_col in &delta_t_cols {
        let delta_t_values = t600_data.column(delta_t_col)?.f64()?;
        
        // Trouver DeltaT_max selon la méthode choisie
        let dt_max = match dt_max_method {
            "default" | "pd" => {
                // Méthode par défaut: maximum sur toute la période
                delta_t_values
                    .into_iter()
                    .filter_map(|v| v)
                    .fold(f64::NEG_INFINITY, f64::max)
            }
            _ => {
                // Pour les autres méthodes, utiliser le maximum simple
                delta_t_values
                    .into_iter()
                    .filter_map(|v| v)
                    .fold(f64::NEG_INFINITY, f64::max)
            }
        };

        // Calculer le flux de sève: K * (DeltaT_max - DeltaT) / DeltaT_max
        let sap_flow_values: Vec<Option<f64>> = delta_t_values
            .into_iter()
            .map(|delta_t| {
                delta_t.map(|dt| {
                    if dt_max > 0.0 {
                        sap_flow_constant * (dt_max - dt) / dt_max
                    } else {
                        0.0
                    }
                })
            })
            .collect();
        
        let sensor_name = &delta_t_col[7..]; // Enlever "DeltaT_"
        let sap_flow_series = Series::new(
            &format!("SapFlow_{}", sensor_name),
            sap_flow_values,
        );
        result_data.push(sap_flow_series);
    }

    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame SapFlow")
}

/// Calcule les agrégations (moyenne, somme) par période
#[allow(dead_code)]
pub fn calculate_aggregation(
    data: &DataFrame,
    columns: &[String],
    _period: &str,
    _operation: &str,
) -> Result<DataFrame> {
    if !data.get_column_names().contains(&"TIMESTAMP") {
        anyhow::bail!("La colonne TIMESTAMP est requise pour les agrégations");
    }

    // Créer une copie du DataFrame avec les colonnes sélectionnées
    let mut selected_cols = vec!["TIMESTAMP".to_string()];
    selected_cols.extend_from_slice(columns);
    
    let df = data.select(&selected_cols)?;
    
    // Note: group_by_dynamic nécessite des features spécifiques de polars
    // Pour l'instant, on retourne une copie du DataFrame filtré
    Ok(df)
}

/// Calcule Tm (température maximale nocturne)
/// 
/// Dispatch vers la méthode appropriée selon le paramètre method
pub fn calculate_tm(t600_data: &DataFrame, method: TmMethod) -> Result<DataFrame> {
    match method {
        TmMethod::Default { nb_max_points } => calculate_tm_default(t600_data, nb_max_points),
        TmMethod::MovingWindow { window_hours } => calculate_tm_moving_window(t600_data, window_hours),
        TmMethod::Predawn { start_hour, end_hour } => calculate_tm_predawn(t600_data, start_hour, end_hour),
        TmMethod::DoubleRegression { min_points } => calculate_tm_double_regression(t600_data, min_points),
        TmMethod::VpdPar { .. } => {
            anyhow::bail!("La méthode VpdPar nécessite des données environnementales (VPD, PAR) non disponibles")
        }
    }
}

/// Calcule Tm via VPD/PAR: pour chaque nuit (20h-08h), on retient le maximum de T600
/// uniquement aux timestamps où VPD <= vpd_threshold ET PAR <= par_threshold.
pub fn calculate_tm_vpd_par(
    t600_data: &DataFrame,
    env: &DataFrame,
    vpd_threshold: f64,
    par_threshold: f64,
) -> Result<DataFrame> {
    // Vérifications colonnes
    for df in [t600_data, env] {
        if !df.get_column_names().contains(&"TIMESTAMP") {
            anyhow::bail!("TIMESTAMP manquant");
        }
    }
    for col in ["VPD", "PAR"] {
        if !env.get_column_names().contains(&col) {
            anyhow::bail!(format!("Colonne {} manquante dans VPD/PAR", col));
        }
    }

    // Jointure sur TIMESTAMP pour aligner VPD/PAR sur les lignes T600 (pas de 30 min)
    use polars::prelude::JoinArgs;
    let joined = t600_data.join(env, ["TIMESTAMP"], ["TIMESTAMP"], JoinArgs::new(JoinType::Inner))?;

    // Extraire timestamps en DateTime
    let ts = joined.column("TIMESTAMP")?.datetime()?;
    let datetimes: Vec<chrono::DateTime<chrono::Utc>> = ts
        .into_iter()
        .filter_map(|opt| opt.map(|t| {
            let secs = t / 1_000_000; let nsecs = ((t % 1_000_000) * 1000) as u32;
            chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
        }))
        .collect();

    // Masque VPD/PAR
    let vpd = joined.column("VPD")?.f64()?;
    let par = joined.column("PAR")?.f64()?;
    let mut valid_row: Vec<bool> = vec![false; joined.height()];
    for i in 0..joined.height() {
        let vpd_ok = vpd.get(i).map(|v| v.is_finite() && v <= vpd_threshold).unwrap_or(false);
        let par_ok = par.get(i).map(|v| v.is_finite() && v <= par_threshold).unwrap_or(false);
        let hour = datetimes[i].hour();
        // Nuit: >=20h ou <8h
        let is_night = hour >= 20 || hour < 8;
        valid_row[i] = vpd_ok && par_ok && is_night;
    }

    // Colonnes T600_ ciblées
    let t600_cols: Vec<String> = joined.get_column_names()
        .iter()
        .filter(|c| c.starts_with("T600_"))
        .map(|s| s.to_string())
        .collect();
    if t600_cols.is_empty() { anyhow::bail!("Aucune colonne T600_ trouvée"); }

    // Grouper par nuit (clé = date de départ à 20h)
    use std::collections::BTreeMap;
    let mut nights: BTreeMap<String, Vec<usize>> = BTreeMap::new();
    for (idx, dt) in datetimes.iter().enumerate() {
        let hour = dt.hour();
        let night_key = if hour >= 20 { dt.date_naive().to_string() } else { (dt.date_naive() - chrono::Duration::days(1)).to_string() };
        if hour >= 20 || hour < 8 { nights.entry(night_key).or_default().push(idx); }
    }

    // Calcul du max filtré par nuit
    let mut out_timestamps: Vec<i64> = Vec::new();
    let mut values_by_col: std::collections::HashMap<String, Vec<Option<f64>>> = std::collections::HashMap::new();
    for c in &t600_cols { values_by_col.insert(c.clone(), Vec::new()); }

    for (night_key, indices) in nights.iter() {
        // Timestamp de sortie = 20h00 du jour night_key
        if let Ok(date) = chrono::NaiveDate::parse_from_str(night_key, "%Y-%m-%d") {
            if let Some(dt) = date.and_hms_opt(20, 0, 0) {
                let ts_out = chrono::DateTime::<chrono::Utc>::from_naive_utc_and_offset(dt, chrono::Utc).timestamp() * 1_000_000;
                out_timestamps.push(ts_out);
            }
        }

        for col in &t600_cols {
            let series = joined.column(col)?.f64()?;
            let mut max_val: Option<f64> = None;
            for &i in indices {
                if valid_row[i] {
                    if let Some(v) = series.get(i) { if v.is_finite() { max_val = Some(max_val.map(|m| m.max(v)).unwrap_or(v)); } }
                }
            }
            values_by_col.get_mut(col).unwrap().push(max_val);
        }
    }

    // Construire DataFrame résultat: TIMESTAMP + Tm_
    let mut out_series: Vec<Series> = Vec::new();
    let ts_series = Series::new("TIMESTAMP", out_timestamps)
        .cast(&DataType::Datetime(TimeUnit::Microseconds, None))?;
    out_series.push(ts_series);
    for col in &t600_cols {
        let tm_name = format!("Tm_{}", &col[5..]);
        let vals = values_by_col.remove(col).unwrap();
        out_series.push(Series::new(&tm_name, vals));
    }
    DataFrame::new(out_series).context("Erreur lors de la création du DataFrame Tm (VPD/PAR)")
}

/// Méthode par défaut: moyenne des N maximums entre 20h et 8h pour chaque nuit
fn calculate_tm_default(t600_data: &DataFrame, nb_max_points: usize) -> Result<DataFrame> {
    let timestamp_col = t600_data.column("TIMESTAMP")?;
    let timestamps = timestamp_col.datetime()?;
    
    // Convertir en DateTime
    let datetime_values: Vec<chrono::DateTime<chrono::Utc>> = timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    // Trouver les colonnes T600_
    let t600_cols: Vec<String> = t600_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("T600_"))
        .map(|s| s.to_string())
        .collect();
    
    if t600_cols.is_empty() {
        anyhow::bail!("Aucune colonne T600_ trouvée");
    }
    
    // Grouper par nuit (20h à 8h du lendemain)
    let mut nights: HashMap<String, Vec<(usize, chrono::DateTime<chrono::Utc>)>> = HashMap::new();
    
    for (idx, dt) in datetime_values.iter().enumerate() {
        let hour = dt.hour();
        let night_key = if hour >= 20 {
            dt.date_naive().to_string()
        } else {
            (dt.date_naive() - Duration::days(1)).to_string()
        };
        
        if hour >= 20 || hour < 8 {
            nights.entry(night_key).or_insert_with(Vec::new).push((idx, *dt));
        }
    }
    
    // Calculer Tm pour chaque nuit
    let mut result_timestamps = Vec::new();
    let mut result_values: HashMap<String, Vec<Option<f64>>> = HashMap::new();
    
    for col in &t600_cols {
        result_values.insert(col.clone(), Vec::new());
    }
    
    for (night_key, night_indices) in nights.iter() {
        for col in &t600_cols {
            let col_values = t600_data.column(col)?.f64()?;
            
            let mut values: Vec<f64> = night_indices
                .iter()
                .filter_map(|(idx, _)| col_values.get(*idx))
                .filter(|v| v.is_finite())
                .collect();
            
            if !values.is_empty() {
                values.sort_by(|a, b| b.partial_cmp(a).unwrap());
                let top_values: Vec<f64> = values.iter().take(nb_max_points).copied().collect();
                if !top_values.is_empty() {
                    let tm = top_values.iter().sum::<f64>() / top_values.len() as f64;
                    result_values.get_mut(col).unwrap().push(Some(tm));
                    continue;
                }
            }
            // Pas de valeur exploitable cette nuit pour cette colonne -> None pour garder les longueurs alignées
            result_values.get_mut(col).unwrap().push(None);
        }
        
        // Créer timestamp pour la nuit (20h00 du jour)
        if let Ok(night_date) = chrono::NaiveDate::parse_from_str(night_key, "%Y-%m-%d") {
            if let Some(timestamp) = night_date.and_hms_opt(20, 0, 0) {
                let dt = chrono::DateTime::<chrono::Utc>::from_naive_utc_and_offset(timestamp, chrono::Utc);
                result_timestamps.push(dt.timestamp() * 1_000_000);
            }
        }
    }
    
    // Créer le DataFrame résultat
    let mut result_data: Vec<Series> = Vec::new();
    // Convertir les timestamps en type Datetime
    let timestamp_series = Series::new("TIMESTAMP", result_timestamps)
        .cast(&DataType::Datetime(TimeUnit::Microseconds, None))?;
    result_data.push(timestamp_series);
    
    for col in &t600_cols {
        let tm_col_name = format!("Tm_{}", &col[5..]);
        let values = result_values.get(col).unwrap();
        result_data.push(Series::new(&tm_col_name, values.clone()));
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Tm")
}

/// Calcule sTm (pente de Tm entre jours consécutifs)
/// sTm = (Tm_aujourd'hui - Tm_hier) / 24
/// Les valeurs sont remplies uniquement entre 8h30 et 19h30 avec un pas de 30 minutes
pub fn calculate_stm(tm_data: &DataFrame, t600_data: &DataFrame) -> Result<DataFrame> {
    if tm_data.height() < 2 {
        anyhow::bail!("Pas assez de données Tm pour calculer sTm");
    }
    
    let timestamp_col = tm_data.column("TIMESTAMP")?;
    let timestamps = timestamp_col.datetime()?;
    
    // Convertir en DateTime
    let tm_datetime_values: Vec<chrono::DateTime<chrono::Utc>> = timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    // Trouver les colonnes Tm_
    let tm_cols: Vec<String> = tm_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("Tm_"))
        .map(|s| s.to_string())
        .collect();
    
    if tm_cols.is_empty() {
        anyhow::bail!("Aucune colonne Tm_ trouvée");
    }
    
    // Utiliser la plage de timestamps de T600 pour avoir tous les pas de 30 minutes
    let t600_timestamp_col = t600_data.column("TIMESTAMP")?;
    let t600_timestamps = t600_timestamp_col.datetime()?;
    
    let t600_datetime_values: Vec<chrono::DateTime<chrono::Utc>> = t600_timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    let start_date = t600_datetime_values.first().ok_or_else(|| anyhow::anyhow!("Pas de timestamp dans T600"))?;
    let end_date = t600_datetime_values.last().ok_or_else(|| anyhow::anyhow!("Pas de timestamp dans T600"))?;
    
    let mut all_timestamps = Vec::new();
    let mut current = *start_date;
    while current <= *end_date {
        all_timestamps.push(current.timestamp() * 1_000_000);
        current = current + Duration::minutes(30);
    }
    
    // Créer un HashMap pour accès rapide aux Tm par date
    let mut tm_by_date: HashMap<String, HashMap<String, f64>> = HashMap::new();
    
    for (idx, dt) in tm_datetime_values.iter().enumerate() {
        let date_key = dt.date_naive().to_string();
        let entry = tm_by_date.entry(date_key).or_insert_with(HashMap::new);
        for col in &tm_cols {
            if let Ok(tm_values) = tm_data.column(col)?.f64() {
                if let Some(val) = tm_values.get(idx) {
                    // Ne pas écraser si déjà présent
                    entry.entry(col.clone()).or_insert(val);
                }
            }
        }
    }
    
    // Calculer sTm pour chaque jour et remplir entre 8h30 et 19h30
    let mut result_data: Vec<Series> = Vec::new();
    let timestamp_series = Series::new("TIMESTAMP", all_timestamps.clone())
        .cast(&DataType::Datetime(TimeUnit::Microseconds, None))?;
    result_data.push(timestamp_series);
    
    // Convertir all_timestamps en DateTime pour filtrage
    let all_datetime_values: Vec<chrono::DateTime<chrono::Utc>> = all_timestamps
        .iter()
        .filter_map(|&ts| {
            let secs = ts / 1_000_000;
            let nsecs = ((ts % 1_000_000) * 1000) as u32;
            chrono::DateTime::from_timestamp(secs, nsecs)
        })
        .collect();
    
    // Trier les dates pour calculer sTm
    let mut sorted_dates: Vec<String> = tm_by_date.keys().cloned().collect();
    sorted_dates.sort();
    
    for col in &tm_cols {
        let mut stm_values: Vec<Option<f64>> = vec![None; all_timestamps.len()];
        
        // Pour chaque jour (à partir du 2ème)
        for i in 1..sorted_dates.len() {
            let current_date_str = &sorted_dates[i];
            let prev_date_str = &sorted_dates[i - 1];
            
            if let (Some(current_tm_vals), Some(prev_tm_vals)) = 
                (tm_by_date.get(current_date_str), tm_by_date.get(prev_date_str)) {
                
                if let (Some(&current_tm), Some(&prev_tm)) = 
                    (current_tm_vals.get(col), prev_tm_vals.get(col)) {
                    
                    // Calculer sTm pour ce jour
                    let stm = (current_tm - prev_tm) / 24.0;
                    
                    // Remplir les valeurs entre 8h30 et 19h30 pour ce jour
                    if let Ok(current_date) = chrono::NaiveDate::parse_from_str(current_date_str, "%Y-%m-%d") {
                        for (idx, dt) in all_datetime_values.iter().enumerate() {
                            if dt.date_naive() == current_date {
                                let hour = dt.hour();
                                let minute = dt.minute();
                                
                                // Entre 8h30 et 19h30
                                let in_range = (hour == 8 && minute >= 30) ||
                                              (hour > 8 && hour < 19) ||
                                              (hour == 19 && minute <= 30);
                                
                                if in_range {
                                    stm_values[idx] = Some(stm);
                                }
                            }
                        }
                    }
                }
            }
        }
        
        let stm_series = Series::new(
            &format!("sTm_{}", &col[3..]),
            stm_values,
        );
        result_data.push(stm_series);
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame sTm")
}

/// Calcule Tmi (Tm interpolé sur la journée)
/// 
/// Méthode par période:
/// - 00h-8h30: Tm du jour précédent (constant)
/// - 8h30-19h30: Tm_hier + (n × sTm) où n = nombre de pas de 30min depuis 8h30
/// - 20h-23h30: Tm du jour actuel (constant)
pub fn calculate_tmi(
    tm_data: &DataFrame,
    stm_data: &DataFrame,
    t600_data: &DataFrame,
) -> Result<DataFrame> {
    if tm_data.is_empty() {
        anyhow::bail!("Données Tm vides");
    }
    
    // Extraire les timestamps de T600 (série temporelle complète)
    let t600_timestamp_col = t600_data.column("TIMESTAMP")?;
    let t600_timestamps = t600_timestamp_col.datetime()?;
    
    // Convertir les timestamps Tm en DateTime
    let tm_timestamp_col = tm_data.column("TIMESTAMP")?;
    let tm_timestamps = tm_timestamp_col.datetime()?;
    
    let tm_datetime_values: Vec<chrono::DateTime<chrono::Utc>> = tm_timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    // Créer un HashMap pour accès rapide aux Tm par date
    let mut tm_by_date: HashMap<String, HashMap<String, f64>> = HashMap::new();
    
    let tm_cols: Vec<String> = tm_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("Tm_"))
        .map(|s| s.to_string())
        .collect();
    
    for (idx, dt) in tm_datetime_values.iter().enumerate() {
        let date_key = dt.date_naive().to_string();
        let mut values = HashMap::new();
        
        for col in &tm_cols {
            if let Ok(tm_values) = tm_data.column(col)?.f64() {
                if let Some(val) = tm_values.get(idx) {
                    values.insert(col.clone(), val);
                }
            }
        }
        
        tm_by_date.insert(date_key, values);
    }
    
    // Créer un HashMap pour accès rapide aux sTm par date
    let stm_timestamp_col = stm_data.column("TIMESTAMP")?;
    let stm_timestamps = stm_timestamp_col.datetime()?;
    
    let stm_datetime_values: Vec<chrono::DateTime<chrono::Utc>> = stm_timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    let mut stm_by_date: HashMap<String, HashMap<String, f64>> = HashMap::new();
    
    let stm_cols: Vec<String> = stm_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("sTm_"))
        .map(|s| s.to_string())
        .collect();
    
    for (idx, dt) in stm_datetime_values.iter().enumerate() {
        let date_key = dt.date_naive().to_string();
        let entry = stm_by_date.entry(date_key).or_insert_with(HashMap::new);
        for col in &stm_cols {
            if let Ok(stm_values) = stm_data.column(col)?.f64() {
                if let Some(val) = stm_values.get(idx) {
                    // sTm est constant dans la journée: mémoriser la première valeur disponible
                    entry.entry(col.clone()).or_insert(val);
                }
            }
        }
    }
    
    // Calculer Tmi pour chaque timestamp T600
    let t600_datetime_values: Vec<chrono::DateTime<chrono::Utc>> = t600_timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    let mut result_data: Vec<Series> = Vec::new();
    result_data.push(t600_timestamp_col.clone());
    
    // Pour chaque colonne Tm
    for tm_col in &tm_cols {
        let suffix = &tm_col[3..];
        let stm_col = format!("sTm_{}", suffix);
        let mut tmi_values: Vec<Option<f64>> = vec![None; t600_data.height()];
        
        for (idx, dt) in t600_datetime_values.iter().enumerate() {
            let hour = dt.hour();
            let minute = dt.minute();
            let current_date = dt.date_naive();
            let current_date_str = current_date.to_string();
            let yesterday_date_str = (current_date - Duration::days(1)).to_string();
            
            if hour >= 20 {
                // Utiliser Tm du jour actuel
                if let Some(tm_vals) = tm_by_date.get(&current_date_str) {
                    if let Some(&tm_val) = tm_vals.get(tm_col) {
                        tmi_values[idx] = Some(tm_val);
                    }
                }
            } else if hour < 8 || (hour == 8 && minute < 30) {
                // Utiliser Tm du jour précédent
                if let Some(tm_vals) = tm_by_date.get(&yesterday_date_str) {
                    if let Some(&tm_val) = tm_vals.get(tm_col) {
                        tmi_values[idx] = Some(tm_val);
                    }
                }
            } else {
                // Entre 8h30 et 19h30: interpolation
                if let Some(tm_vals) = tm_by_date.get(&yesterday_date_str) {
                    if let Some(&base_tm) = tm_vals.get(tm_col) {
                        if let Some(stm_vals) = stm_by_date.get(&current_date_str) {
                            if let Some(&stm_val) = stm_vals.get(&stm_col) {
                                // Calculer n (nombre de pas de 30min depuis 8h30)
                                let minutes_since_830 = (hour as i64 - 8) * 60 + minute as i64 - 30;
                                let n = minutes_since_830 as f64 / 30.0;
                                
                                let tmi = base_tm + (n * stm_val);
                                tmi_values[idx] = Some(tmi);
                            }
                        }
                    }
                }
            }
        }
        
        result_data.push(Series::new(&format!("Tmi_{}", suffix), tmi_values));
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Tmi")
}

/// Calcule K (ratio thermique normalisé)
/// K = (Tmi - T600) / T600
/// Les valeurs négatives sont remises à zéro
pub fn calculate_k(tmi_data: &DataFrame, t600_data: &DataFrame) -> Result<DataFrame> {
    let mut result_data: Vec<Series> = Vec::new();
    result_data.push(tmi_data.column("TIMESTAMP")?.clone());
    
    // Trouver les colonnes Tmi_
    let tmi_cols: Vec<String> = tmi_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("Tmi_"))
        .map(|s| s.to_string())
        .collect();
    
    for tmi_col in &tmi_cols {
        let suffix = &tmi_col[4..];
        let t600_col_name = format!("T600_{}", suffix);
        
        if let Ok(tmi_values) = tmi_data.column(tmi_col)?.f64() {
            if let Ok(t600_values) = t600_data.column(&t600_col_name)?.f64() {
                let k_values: Vec<Option<f64>> = (0..tmi_data.height())
                    .map(|i| {
                        match (tmi_values.get(i), t600_values.get(i)) {
                            (Some(tmi), Some(t600)) if t600 != 0.0 => {
                                let k = (tmi - t600) / t600;
                                // Remettre les valeurs négatives à zéro
                                Some(if k < 0.0 { 0.0 } else { k })
                            }
                            _ => None,
                        }
                    })
                    .collect();
                
                result_data.push(Series::new(&format!("k_{}", suffix), k_values));
            }
        }
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame K")
}

/// Calcule le flux de sève selon la formule de Granier
/// Js = α × K^β
pub fn calculate_sapflow_granier(k_data: &DataFrame, alpha: f64, beta: f64) -> Result<DataFrame> {
    let mut result_data: Vec<Series> = Vec::new();
    result_data.push(k_data.column("TIMESTAMP")?.clone());
    
    // Trouver les colonnes k_
    let k_cols: Vec<String> = k_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("k_"))
        .map(|s| s.to_string())
        .collect();
    
    for k_col in &k_cols {
        let k_values = k_data.column(k_col)?.f64()?;
        
        let sapflow_values: Vec<Option<f64>> = k_values
            .into_iter()
            .map(|k| k.map(|k_val| alpha * k_val.powf(beta)))
            .collect();
        
        let suffix = &k_col[2..];
        result_data.push(Series::new(&format!("sap_flow_{}", suffix), sapflow_values));
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Sap Flow")
}

/// Méthode fenêtre glissante: maximum dans une fenêtre centrée
fn calculate_tm_moving_window(t600_data: &DataFrame, window_hours: usize) -> Result<DataFrame> {
    let timestamp_col = t600_data.column("TIMESTAMP")?;
    let timestamps = timestamp_col.datetime()?;
    
    let datetime_values: Vec<chrono::DateTime<chrono::Utc>> = timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    let t600_cols: Vec<String> = t600_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("T600_"))
        .map(|s| s.to_string())
        .collect();
    
    let window_duration = Duration::hours(window_hours as i64);
    let mut result_data: Vec<Series> = Vec::new();
    result_data.push(timestamp_col.clone());
    
    for col in &t600_cols {
        let col_values = t600_data.column(col)?.f64()?;
        let mut tm_values: Vec<Option<f64>> = Vec::new();
        
        for (_i, current_time) in datetime_values.iter().enumerate() {
            let window_start = *current_time - window_duration / 2;
            let window_end = *current_time + window_duration / 2;
            
            let max_in_window = datetime_values
                .iter()
                .enumerate()
                .filter(|(_, dt)| **dt >= window_start && **dt <= window_end)
                .filter_map(|(idx, _)| col_values.get(idx))
                .max_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            
            tm_values.push(max_in_window);
        }
        
        result_data.push(Series::new(&format!("Tm_{}", &col[5..]), tm_values));
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Tm (MovingWindow)")
}

/// Méthode pré-aube: maximum dans la période avant le lever du soleil
fn calculate_tm_predawn(t600_data: &DataFrame, start_hour: u32, end_hour: u32) -> Result<DataFrame> {
    let timestamp_col = t600_data.column("TIMESTAMP")?;
    let timestamps = timestamp_col.datetime()?;
    
    let datetime_values: Vec<chrono::DateTime<chrono::Utc>> = timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    let t600_cols: Vec<String> = t600_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("T600_"))
        .map(|s| s.to_string())
        .collect();
    
    let mut result_data: Vec<Series> = Vec::new();
    result_data.push(timestamp_col.clone());
    
    for col in &t600_cols {
        let col_values = t600_data.column(col)?.f64()?;
        let mut tm_values: Vec<Option<f64>> = Vec::new();
        let mut current_tm: Option<f64> = None;
        
        for (_i, dt) in datetime_values.iter().enumerate() {
            let hour = dt.hour();
            
            // Si on est dans la période pré-aube, calculer un nouveau Tm
            if hour >= start_hour && hour < end_hour {
                let date = dt.date_naive();
                
                let predawn_max = datetime_values
                    .iter()
                    .enumerate()
                    .filter(|(_, p_dt)| {
                        p_dt.date_naive() == date &&
                        p_dt.hour() >= start_hour &&
                        p_dt.hour() < end_hour
                    })
                    .filter_map(|(idx, _)| col_values.get(idx))
                    .max_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
                
                current_tm = predawn_max;
            }
            
            tm_values.push(current_tm);
        }
        
        result_data.push(Series::new(&format!("Tm_{}", &col[5..]), tm_values));
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Tm (Predawn)")
}

/// Méthode double régression: enveloppe supérieure lissée des maxima nocturnes
fn calculate_tm_double_regression(t600_data: &DataFrame, min_points: usize) -> Result<DataFrame> {
    let timestamp_col = t600_data.column("TIMESTAMP")?;
    let timestamps = timestamp_col.datetime()?;
    
    let datetime_values: Vec<chrono::DateTime<chrono::Utc>> = timestamps
        .into_iter()
        .filter_map(|ts| {
            ts.map(|t| {
                let secs = t / 1_000_000;
                let nsecs = ((t % 1_000_000) * 1000) as u32;
                chrono::DateTime::from_timestamp(secs, nsecs).unwrap_or_default()
            })
        })
        .collect();
    
    let t600_cols: Vec<String> = t600_data
        .get_column_names()
        .iter()
        .filter(|col| col.starts_with("T600_"))
        .map(|s| s.to_string())
        .collect();
    
    // Grouper par nuit et trouver les maxima
    let mut nights: HashMap<String, Vec<usize>> = HashMap::new();
    
    for (idx, dt) in datetime_values.iter().enumerate() {
        let hour = dt.hour();
        let night_key = if hour >= 20 {
            dt.date_naive().to_string()
        } else {
            (dt.date_naive() - Duration::days(1)).to_string()
        };
        
        if hour >= 20 || hour < 8 {
            nights.entry(night_key).or_insert_with(Vec::new).push(idx);
        }
    }
    
    let mut result_data: Vec<Series> = Vec::new();
    let mut result_timestamps = Vec::new();
    let mut result_values: HashMap<String, Vec<Option<f64>>> = HashMap::new();
    
    for col in &t600_cols {
        result_values.insert(col.clone(), Vec::new());
    }
    
    // Calculer les maxima quotidiens
    let mut daily_maxima: HashMap<String, HashMap<String, f64>> = HashMap::new();
    
    for (night_key, night_indices) in &nights {
        for col in &t600_cols {
            let col_values = t600_data.column(col)?.f64()?;
            
            let max_val = night_indices
                .iter()
                .filter_map(|&idx| col_values.get(idx))
                .max_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            
            if let Some(max) = max_val {
                daily_maxima
                    .entry(night_key.clone())
                    .or_insert_with(HashMap::new)
                    .insert(col.clone(), max);
            }
        }
    }
    
    // Appliquer lissage (moyenne mobile)
    let window = min_points.max(3);
    let sorted_nights: Vec<String> = {
        let mut keys: Vec<String> = nights.keys().cloned().collect();
        keys.sort();
        keys
    };
    
    for (night_idx, night_key) in sorted_nights.iter().enumerate() {
        if let Ok(night_date) = chrono::NaiveDate::parse_from_str(night_key, "%Y-%m-%d") {
            if let Some(timestamp) = night_date.and_hms_opt(20, 0, 0) {
                let dt = chrono::DateTime::<chrono::Utc>::from_naive_utc_and_offset(timestamp, chrono::Utc);
                result_timestamps.push(dt.timestamp() * 1_000_000);
                
                for col in &t600_cols {
                    let start = night_idx.saturating_sub(window / 2);
                    let end = (night_idx + window / 2 + 1).min(sorted_nights.len());
                    
                    let values: Vec<f64> = sorted_nights[start..end]
                        .iter()
                        .filter_map(|nk| daily_maxima.get(nk)?.get(col).copied())
                        .collect();
                    
                    let avg = if !values.is_empty() {
                        Some(values.iter().sum::<f64>() / values.len() as f64)
                    } else {
                        None
                    };
                    
                    result_values.get_mut(col).unwrap().push(avg);
                }
            }
        }
    }
    
    // Convertir les timestamps en type Datetime
    let timestamp_series = Series::new("TIMESTAMP", result_timestamps)
        .cast(&DataType::Datetime(TimeUnit::Microseconds, None))?;
    result_data.push(timestamp_series);
    
    for col in &t600_cols {
        let tm_col_name = format!("Tm_{}", &col[5..]);
        let values = result_values.get(col).unwrap();
        result_data.push(Series::new(&tm_col_name, values.clone()));
    }
    
    DataFrame::new(result_data).context("Erreur lors de la création du DataFrame Tm (DoubleRegression)")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_timestamp_pattern() {
        assert_eq!(TIMESTAMP_PATTERN.len(), 11);
        assert_eq!(TIMESTAMP_PATTERN.iter().sum::<i64>(), 1890);
    }
}
