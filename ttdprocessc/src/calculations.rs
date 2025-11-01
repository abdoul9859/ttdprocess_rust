/// Module de calcul pour le traitement des données de flux de sève
/// 
/// Ce module implémente la chaîne complète de calculs pour analyser les données
/// de capteurs de flux de sève (Sap Flow) selon la méthode TDP (Thermal Dissipation Probe).
/// 
/// ## Chaîne de calcul
/// 1. **Tslope** : Calcul de la pente thermique (°C/s)
/// 2. **Baseline** : Ligne de base thermique avec correction cyclique
/// 3. **Delta T** : Différence entre signal et baseline
/// 4. **T600** : Extraction des valeurs toutes les 30 minutes
/// 5. **Tm** : Température maximale nocturne (différentes méthodes)
/// 6. **sTm** : Pente de Tm entre jours consécutifs
/// 7. **Tmi** : Tm interpolé sur la journée
/// 8. **K** : Ratio thermique normalisé
/// 9. **Sap Flow** : Flux de sève final (formule de Granier)

use std::collections::HashMap;
use chrono::{DateTime, Duration, Timelike};
use rayon::prelude::*;

/// Pattern cyclique des intervalles de temps entre mesures (en secondes)
/// Total d'un cycle : 31.5 minutes (1890 secondes)
pub const TIMESTAMP_PATTERN: [i64; 11] = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600];

/// Point de données brutes avec timestamp et valeurs de capteurs
#[derive(Debug, Clone)]
pub struct DataPoint {
    pub timestamp: DateTime<chrono::Utc>,
    pub values: HashMap<String, f64>,
}

/// Calcule Tslope pour les capteurs SF_ (Sap Flow)
/// 
/// ## Méthode
/// - Divise les données en fenêtres de 30 minutes
/// - Pour chaque fenêtre [t, t+30min) :
///   - Trouve la valeur exacte à t
///   - Trouve la valeur exacte à t+20min
///   - Calcule : Tslope = (v_end - v_start) / 1200 secondes
/// - Applique ce Tslope à tous les points dans la fenêtre
/// 
/// ## Paramètres
/// - `data` : Points de données avec colonnes SF_*
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes Tslope_SF_*
fn calculate_tslope_sf_window(data: &[DataPoint]) -> Vec<CalculationResult> {
    use chrono::{Duration, Timelike};

    let mut results = Vec::new();
    if data.is_empty() { return results; }

    // Colonnes SF_
    let sf_columns: Vec<String> = {
        use std::collections::HashSet;
        let mut set = HashSet::new();
        for p in data { for k in p.values.keys() { if k.to_uppercase().starts_with("SF_") { set.insert(k.clone()); } } }
        let mut v: Vec<String> = set.into_iter().collect();
        v.sort();
        v
    };

    // Si aucune SF_, retourner timestamps avec valeurs vides
    if sf_columns.is_empty() {
        for p in data { results.push(CalculationResult { timestamp: p.timestamp, values: HashMap::new() }); }
        return results;
    }

    results = data.iter().map(|p| CalculationResult { timestamp: p.timestamp, values: HashMap::new() }).collect();

    let start_ts = data.first().unwrap().timestamp;
    let end_ts = data.last().unwrap().timestamp;

    let ceil_30 = |dt: DateTime<chrono::Utc>| -> DateTime<chrono::Utc> {
        let mins = dt.minute() as i64;
        let add = if mins % 30 == 0 && dt.second() == 0 { 0 } else { 30 - (mins % 30) as i64 };
        dt + Duration::minutes(add)
    };

    // La première fenêtre commence au premier timestamp des données
    let mut t = start_ts;
    let end_ceil = ceil_30(end_ts);

    let find_exact_value = |target: DateTime<chrono::Utc>, col: &str| -> Option<f64> {
        for p in data {
            if p.timestamp == target {
                return p.values.get(col).copied();
            }
        }
        None
    };

    let mut i_start = 0usize;
    while t <= end_ceil {
        let next_t = t + Duration::minutes(30);
        let t_end20 = t + Duration::minutes(20);

        let mut slopes: Vec<(String, f64)> = Vec::new();
        for col in &sf_columns {
            if let (Some(v_start), Some(v_end)) = (find_exact_value(t, col), find_exact_value(t_end20, col)) {
                let slope = (v_end - v_start) / 1200.0;
                slopes.push((format!("Tslope_{}", col), slope));
            }
        }

        if !slopes.is_empty() {
            // Appliquer aux lignes dans [t, next_t)
            while i_start < results.len() {
                let ts = results[i_start].timestamp;
                if ts >= next_t { break; }
                if ts >= t {
                    for (k, v) in &slopes { results[i_start].values.insert(k.clone(), *v); }
                }
                i_start += 1;
            }
        }

        t = next_t;
    }

    results
}

/// Calcule Tslope pour les capteurs TC_ (Thermocouple)
/// 
/// ## Méthode
/// - Divise les données en fenêtres de 30 minutes
/// - Pour chaque fenêtre [t, t+30min) :
///   - Trouve la valeur exacte à t
///   - Trouve la valeur exacte à t+20min
///   - Calcule : Tslope = (v_end - v_start) / 1200 secondes
/// - Applique ce Tslope à tous les points dans la fenêtre
/// 
/// ## Paramètres
/// - `data` : Points de données avec colonnes TC_*
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes Tslope_TC_*
fn calculate_tslope_tc(data: &[DataPoint]) -> Vec<CalculationResult> {
    use chrono::{Duration, Timelike};

    let mut results = Vec::new();
    if data.is_empty() { return results; }

    // Récupérer toutes les colonnes TC_ présentes
    let tc_columns: Vec<String> = {
        use std::collections::HashSet;
        let mut set = HashSet::new();
        for p in data {
            for k in p.values.keys() {
                if k.to_uppercase().starts_with("TC_") { set.insert(k.clone()); }
            }
        }
        let mut v: Vec<String> = set.into_iter().collect();
        v.sort();
        v
    };

    if tc_columns.is_empty() {
        // Pas de colonnes TC_, retourner résultats vides (timestamps + maps vides)
        for p in data { results.push(CalculationResult { timestamp: p.timestamp, values: HashMap::new() }); }
        return results;
    }

    // Préparer résultats initialisés aux timestamps d'origine
    results = data.iter().map(|p| CalculationResult { timestamp: p.timestamp, values: HashMap::new() }).collect();

    // Déterminer la plage de temps et construire les bornes 30 minutes
    let start_ts = data.first().unwrap().timestamp;
    let end_ts = data.last().unwrap().timestamp;

    let ceil_30 = |dt: DateTime<chrono::Utc>| -> DateTime<chrono::Utc> {
        let mins = dt.minute() as i64;
        let add = if mins % 30 == 0 && dt.second() == 0 { 0 } else { 30 - (mins % 30) as i64 };
        dt + Duration::minutes(add)
    };

    // La première fenêtre commence au premier timestamp des données
    let mut t = start_ts;
    let end_ceil = ceil_30(end_ts);

    // Fonction utilitaire: trouver la valeur exacte au timestamp
    let find_exact_value = |target: DateTime<chrono::Utc>, col: &str| -> Option<f64> {
        for p in data {
            if p.timestamp == target {
                return p.values.get(col).copied();
            }
        }
        None
    };

    let mut i_start = 0usize;
    while t <= end_ceil {
        let next_t = t + Duration::minutes(30);
        let t_end20 = t + Duration::minutes(20);

        let mut slopes: Vec<(String, f64)> = Vec::new();
        for col in &tc_columns {
            if let (Some(v_start), Some(v_end)) = (find_exact_value(t, col), find_exact_value(t_end20, col)) {
                let slope = (v_end - v_start) / 1200.0;
                slopes.push((format!("Tslope_{}", col), slope));
            }
        }

        if !slopes.is_empty() {
            // Appliquer aux lignes dans [t, next_t)
            while i_start < results.len() {
                let ts = results[i_start].timestamp;
                if ts >= next_t { break; }
                if ts >= t {
                    for (k, v) in &slopes { results[i_start].values.insert(k.clone(), *v); }
                }
                i_start += 1;
            }
        }

        t = next_t;
    }

    results
}

/// Résultat d'un calcul avec timestamp et valeurs calculées
#[derive(Debug, Clone)]
pub struct CalculationResult {
    pub timestamp: DateTime<chrono::Utc>,
    pub values: HashMap<String, f64>,
}

/// Calcule Tslope pour tous les capteurs (SF_ et TC_)
/// 
/// ## Description
/// Fonction principale qui combine les calculs Tslope pour tous types de capteurs.
/// Détecte automatiquement les colonnes SF_ et TC_ et applique la méthode appropriée.
/// 
/// ## Méthode
/// 1. Calcule Tslope pour SF_ (valeurs exactes aux timestamps)
/// 2. Calcule Tslope pour TC_ (valeurs exactes aux timestamps)
/// 3. Fusionne les résultats par timestamp
/// 
/// ## Paramètres
/// - `data` : Points de données brutes
/// 
/// ## Retour
/// Vecteur de résultats fusionnés avec toutes les colonnes Tslope_*
pub fn calculate_tslope(data: &[DataPoint]) -> Vec<CalculationResult> {
    use std::collections::{HashMap as Map, HashSet};

    // Collecter les colonnes par préfixe et toutes les colonnes numériques disponibles
    let mut sf_cols: HashSet<String> = HashSet::new();
    let mut tc_cols: HashSet<String> = HashSet::new();
    let mut all_cols: HashSet<String> = HashSet::new();

    for p in data {
        for k in p.values.keys() {
            let ku = k.to_uppercase();
            if ku.starts_with("SF_") { sf_cols.insert(k.clone()); }
            if ku.starts_with("TC_") { tc_cols.insert(k.clone()); }
            all_cols.insert(k.clone());
        }
    }

    // Choisir les colonnes cible: priorité aux SF_/TC_. Si aucune n'existe, prendre toutes les colonnes numériques
    let mut target_cols: Vec<String> = if !sf_cols.is_empty() || !tc_cols.is_empty() {
        sf_cols.union(&tc_cols).cloned().collect()
    } else {
        all_cols.iter().cloned().collect()
    };
    target_cols.sort();

    // Calculer Tslope pour les colonnes sélectionnées
    let tslope_generic = calculate_tslope_for_columns(data, &target_cols);

    // Fusionner par timestamp (déjà aligné, mais on garde la fusion par sécurité)
    let mut by_ts: Map<i64, CalculationResult> = Map::new();
    for r in tslope_generic.into_iter() {
        let key = r.timestamp.timestamp();
        if let Some(entry) = by_ts.get_mut(&key) {
            for (k, v) in r.values { entry.values.insert(k, v); }
        } else {
            by_ts.insert(key, r);
        }
    }

    let mut merged: Vec<CalculationResult> = by_ts.into_values().collect();
    merged.sort_by_key(|r| r.timestamp);
    merged
}

/// Helper générique: calcule Tslope pour une liste explicite de colonnes.
fn calculate_tslope_for_columns(data: &[DataPoint], columns: &[String]) -> Vec<CalculationResult> {
    use chrono::{DateTime, Duration, Timelike};
    use std::collections::HashMap as Map;
    let mut results = Vec::new();
    if data.is_empty() { return results; }

    // Initialiser résultats aux timestamps
    results = data.iter().map(|p| CalculationResult { timestamp: p.timestamp, values: Map::new() }).collect();

    let start_ts = data.first().unwrap().timestamp;
    let end_ts = data.last().unwrap().timestamp;

    let ceil_30 = |dt: DateTime<chrono::Utc>| -> DateTime<chrono::Utc> {
        let mins = dt.minute() as i64;
        let add = if mins % 30 == 0 && dt.second() == 0 { 0 } else { 30 - (mins % 30) as i64 };
        dt + Duration::minutes(add)
    };

    let mut t = start_ts;
    let end_ceil = ceil_30(end_ts);

    let find_exact_value = |target: DateTime<chrono::Utc>, col: &str| -> Option<f64> {
        for p in data { if p.timestamp == target { return p.values.get(col).copied(); } }
        None
    };

    let mut i_start = 0usize;
    while t <= end_ceil {
        let next_t = t + Duration::minutes(30);
        let t_end20 = t + Duration::minutes(20);

        let mut slopes: Vec<(String, f64)> = Vec::new();
        for col in columns {
            if let (Some(v_start), Some(v_end)) = (find_exact_value(t, col), find_exact_value(t_end20, col)) {
                let slope = (v_end - v_start) / 1200.0;
                slopes.push((format!("Tslope_{}", col), slope));
            }
        }

        if !slopes.is_empty() {
            while i_start < results.len() {
                let ts = results[i_start].timestamp;
                if ts >= next_t { break; }
                if ts >= t {
                    for (k, v) in &slopes { results[i_start].values.insert(k.clone(), *v); }
                }
                i_start += 1;
            }
        }

        t = next_t;
    }

    results
}

/// Calcule la Baseline thermique avec correction cyclique
/// 
/// ## Description
/// La baseline représente la température de référence sans flux de sève.
/// Elle est calculée de manière incrémentale en suivant le pattern cyclique.
/// 
/// ## Méthode
/// - Ligne 0 : baseline = valeur initiale
/// - Lignes normales : baseline = baseline_précédente + (Tslope × timestep)
/// - Aux points 300s (2ème occurrence) et 600s : copie directe de la valeur SF
/// 
/// ## Paramètres
/// - `data` : Points de données brutes
/// - `tslope_data` : Résultats du calcul Tslope
/// - `pattern` : Pattern cyclique des timesteps
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes Baseline_*
pub fn calculate_baseline(
    data: &[DataPoint],
    tslope_data: &[CalculationResult],
    pattern: &[i64],
) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if data.is_empty() {
        return results;
    }

    // Trouver les colonnes qui ont un Tslope calculé
    let mut columns_with_tslope: Vec<String> = Vec::new();
    if let Some(first_tslope) = tslope_data.first() {
        for tslope_key in first_tslope.values.keys() {
            // Extraire le nom de la colonne originale depuis "Tslope_XXX"
            if let Some(original_col) = tslope_key.strip_prefix("Tslope_") {
                columns_with_tslope.push(original_col.to_string());
            }
        }
    }

    if columns_with_tslope.is_empty() {
        return results;
    }

    // Pour chaque colonne, calculer la baseline (en parcourant les lignes avec un état de pattern)
    let mut pattern_pos: usize = 0;
    let mut _reinit_count = 0; // compteur utilisé seulement pour debug; préfixe '_' pour éviter le warning
    let mut count_300_in_cycle: usize = 0; // compte les pas de 300s dans le cycle courant
    
    // logs supprimés
    
    for i in 0..data.len() {
        let mut baseline_values = HashMap::new();

        // Décision de réinitialisation au NIVEAU LIGNE (commune à toutes les colonnes)
        // IMPORTANT: on ne consomme PAS de pas de pattern pour i==0 (ligne d'initialisation)
        let mut current_timestep: i64 = 0;
        let mut should_reinit_row = false;
        if i > 0 {
            current_timestep = pattern[pattern_pos];
            match current_timestep {
                600 => {
                    should_reinit_row = true;
                    count_300_in_cycle = 0;
                }
                300 => {
                    count_300_in_cycle += 1;
                    if count_300_in_cycle == 2 {
                        should_reinit_row = true;
                        count_300_in_cycle = 0;
                    }
                }
                _ => {}
            }
        }

        for data_col in &columns_with_tslope {
            let baseline_col = format!("Baseline_{}", data_col);

            if i == 0 {
                // La première valeur est toujours la valeur de la colonne
                if let Some(&val) = data[i].values.get(data_col) {
                    baseline_values.insert(baseline_col, val);
                }
            } else {
                // logs supprimés

                if should_reinit_row {
                    _reinit_count += 1;
                    // Réinitialisation : copier la valeur BRUTE du capteur (pas la baseline calculée)
                    if let Some(&raw_value) = data[i].values.get(data_col) {
                        baseline_values.insert(baseline_col, raw_value);
                    }
                } else {
                    // Calculer baseline = baseline_précédente + (tslope * timestep)
                    if let Some(prev_result) = results.get(i - 1) {
                        if let Some(&prev_baseline) = prev_result.values.get(&baseline_col) {
                            let tslope_col = format!("Tslope_{}", data_col);
                            if let Some(&tslope) = tslope_data.get(i)
                                .and_then(|r| r.values.get(&tslope_col)) {
                                let new_baseline = prev_baseline + (tslope * current_timestep as f64);
                                baseline_values.insert(baseline_col, new_baseline);
                            }
                        }
                    }
                }
            }
        }

        results.push(CalculationResult {
            timestamp: data[i].timestamp,
            values: baseline_values,
        });

        // Avancer dans le pattern cyclique (une fois par ligne, SAUF i==0)
        if i > 0 {
            pattern_pos = (pattern_pos + 1) % pattern.len();
        }
    }

    // logs supprimés
    results
}

/// Calcule Delta T (différence thermique)
/// 
/// ## Description
/// Delta T représente la différence entre le signal mesuré et la baseline.
/// C'est l'indicateur de base du flux de sève.
/// 
/// ## Formule
/// DeltaT = Valeur_capteur - Baseline
/// 
/// ## Paramètres
/// - `sf_data` : Points de données brutes
/// - `baseline_data` : Résultats du calcul Baseline
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes DeltaT_*
pub fn calculate_delta_t(
    sf_data: &[DataPoint],
    baseline_data: &[CalculationResult],
) -> Vec<CalculationResult> {
    if sf_data.is_empty() || baseline_data.is_empty() {
        return Vec::new();
    }

    // Trouver les colonnes qui ont une Baseline calculée
    let columns_with_baseline: Vec<String> = baseline_data.first()
        .map(|first_baseline| {
            first_baseline.values.keys()
                .filter_map(|baseline_key| baseline_key.strip_prefix("Baseline_"))
                .map(|s| s.to_string())
                .collect()
        })
        .unwrap_or_default();

    // Paralléliser le calcul de DeltaT pour chaque ligne
    (0..sf_data.len().min(baseline_data.len()))
        .into_par_iter()
        .map(|i| {
            let delta_values: HashMap<String, f64> = columns_with_baseline
                .iter()
                .filter_map(|data_col| {
                    let baseline_col = format!("Baseline_{}", data_col);
                    let delta_col = format!("DeltaT_{}", data_col);
                    
                    if let (Some(&val), Some(&baseline_val)) = (
                        sf_data[i].values.get(data_col),
                        baseline_data[i].values.get(&baseline_col),
                    ) {
                        Some((delta_col, val - baseline_val))
                    } else {
                        None
                    }
                })
                .collect();

            CalculationResult {
                timestamp: sf_data[i].timestamp,
                values: delta_values,
            }
        })
        .collect()
}

/// Extrait T600 (valeurs toutes les 30 minutes)
/// 
/// ## Description
/// Réduit la fréquence d'échantillonnage en ne gardant que les mesures
/// aux timestamps exacts (0 ou 30 minutes, 0 secondes).
/// 
/// ## Méthode
/// Filtre les lignes où minute ∈ {0, 30} ET seconde = 0
/// 
/// ## Paramètres
/// - `delta_t_data` : Résultats du calcul Delta T
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes T600_* (sous-ensemble temporel)
pub fn create_t600_dataframe(delta_t_data: &[CalculationResult]) -> Vec<CalculationResult> {
    delta_t_data
        .par_iter()
        .filter_map(|point| {
            let minute = point.timestamp.minute();
            let second = point.timestamp.second();

            // Garder uniquement les timestamps à 0 ou 30 minutes, 0 seconde
            if (minute == 0 || minute == 30) && second == 0 {
                let t600_values: HashMap<String, f64> = point.values
                    .iter()
                    .filter_map(|(key, &value)| {
                        if key.starts_with("DeltaT_") {
                            let new_key = format!("T600_{}", &key[7..]);
                            Some((new_key, value))
                        } else {
                            None
                        }
                    })
                    .collect();

                Some(CalculationResult {
                    timestamp: point.timestamp,
                    values: t600_values,
                })
            } else {
                None
            }
        })
        .collect()
}

/// Méthodes de calcul de Tm (température maximale nocturne)
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum TmMethod {
    /// Moyenne des N maximums entre 20h-8h (méthode par défaut)
    Default { nb_max_points: usize },
    /// Fenêtre glissante centrée
    MovingWindow { window_hours: usize },
    /// Maximum dans la période pré-aube
    Predawn { start_hour: u32, end_hour: u32 },
    /// Double régression avec lissage
    DoubleRegression { min_points: usize },
    /// Basé sur VPD et PAR
    VpdPar { vpd_threshold: f64, par_threshold: f64 },
}

/// Calcule Tm (température maximale nocturne)
/// 
/// ## Description
/// Tm représente la température maximale atteinte la nuit quand il n'y a pas de flux.
/// Plusieurs méthodes sont disponibles selon les conditions expérimentales.
/// 
/// ## Méthodes disponibles
/// - **Default** : Moyenne des N plus grandes valeurs entre 20h-8h
/// - **MovingWindow** : Maximum dans une fenêtre glissante
/// - **Predawn** : Maximum dans la période pré-aube (avant lever du soleil)
/// - **DoubleRegression** : Enveloppe supérieure lissée
/// 
/// ## Paramètres
/// - `t600_data` : Données T600
/// - `method` : Méthode de calcul à utiliser
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes Tm_*
pub fn calculate_tm(
    t600_data: &[CalculationResult],
    method: TmMethod,
) -> Vec<CalculationResult> {
    match method {
        TmMethod::Default { nb_max_points } => calculate_tm_default(t600_data, nb_max_points),
        TmMethod::MovingWindow { window_hours } => calculate_tm_moving_window(t600_data, window_hours),
        TmMethod::Predawn { start_hour, end_hour } => calculate_tm_predawn(t600_data, start_hour, end_hour),
        TmMethod::DoubleRegression { min_points } => calculate_tm_double_regression(t600_data, min_points),
        _ => Vec::new(), // VpdPar nécessite des données supplémentaires via calculate_tm_vpd_par
    }
}

/// Calcule Tm en utilisant des conditions environnementales (VPD et PAR)
///
/// Règle:
/// - On maintient, pour chaque capteur, le maximum T600 atteint uniquement aux instants où
///   VPD <= vpd_threshold ET PAR <= par_threshold.
/// - Le résultat est une série temporelle Tm_* où la valeur courante est le meilleur max
///   observé jusque-là sous ces conditions (comportement en escalier).
pub fn calculate_tm_vpd_par(
    t600_data: &[CalculationResult],
    raw_data: &[DataPoint],
    vpd_threshold: f64,
    par_threshold: f64,
) -> Vec<CalculationResult> {
    use std::collections::HashMap as Map;
    if t600_data.is_empty() || raw_data.is_empty() { return Vec::new(); }

    // Indexer les mesures environnementales par timestamp (seconde près)
    let mut env_by_ts: Map<i64, (Option<f64>, Option<f64>)> = Map::new();

    // Détection des clés VPD et PAR dans les données brutes
    let mut vpd_keys: Vec<String> = Vec::new();
    let mut par_keys: Vec<String> = Vec::new();
    for p in raw_data {
        for k in p.values.keys() {
            let ku = k.to_uppercase();
            if ku.contains("VPD") { vpd_keys.push(k.clone()); }
            if ku.contains("PAR") || ku.contains("RAD") || ku.contains("RG") { par_keys.push(k.clone()); }
        }
        if !vpd_keys.is_empty() || !par_keys.is_empty() { break; }
    }

    // Remplir l'index environnemental
    for p in raw_data {
        let ts = p.timestamp.timestamp();
        let vpd = vpd_keys.iter().find_map(|k| p.values.get(k).copied());
        let par = par_keys.iter().find_map(|k| p.values.get(k).copied());
        env_by_ts.insert(ts, (vpd, par));
    }

    // Colonnes T600_* disponibles
    let mut t600_cols: Vec<String> = Vec::new();
    if let Some(first) = t600_data.first() {
        for k in first.values.keys() { if k.starts_with("T600_") { t600_cols.push(k.clone()); } }
    }

    // État courant des Tm par capteur
    let mut current_tm: Map<String, f64> = Map::new();
    let mut results: Vec<CalculationResult> = Vec::with_capacity(t600_data.len());

    for point in t600_data {
        let ts = point.timestamp.timestamp();
        let cond_ok = if let Some((vpd_opt, par_opt)) = env_by_ts.get(&ts) {
            let vpd_ok = vpd_opt.map(|v| v.is_finite() && v <= vpd_threshold).unwrap_or(false);
            let par_ok = par_opt.map(|v| v.is_finite() && v <= par_threshold).unwrap_or(false);
            vpd_ok && par_ok
        } else { false };

        if cond_ok {
            for col in &t600_cols {
                if let Some(&val) = point.values.get(col) {
                    let entry = current_tm.entry(col.clone()).or_insert(f64::MIN);
                    if val.is_finite() && val > *entry { *entry = val; }
                }
            }
        }

        // Émettre valeurs Tm_*
        let mut tm_values: Map<String, f64> = Map::new();
        for (col, &v) in &current_tm {
            if v.is_finite() {
                tm_values.insert(format!("Tm_{}", &col[5..]), v);
            }
        }

        results.push(CalculationResult { timestamp: point.timestamp, values: tm_values });
    }

    results
}

/// Méthode par défaut: moyenne des N maximums entre 20h et 8h pour chaque nuit
fn calculate_tm_default(t600_data: &[CalculationResult], nb_max_points: usize) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if t600_data.is_empty() {
        return results;
    }

    // Trouver les colonnes T600_
    let mut t600_columns: Vec<String> = Vec::new();
    if let Some(first_point) = t600_data.first() {
        for key in first_point.values.keys() {
            if key.starts_with("T600_") {
                t600_columns.push(key.clone());
            }
        }
    }

    // Grouper par nuit (20h à 8h du lendemain)
    let mut nights: HashMap<String, Vec<&CalculationResult>> = HashMap::new();

    for point in t600_data {
        let hour = point.timestamp.hour();
        let night_key = if hour >= 20 {
            point.timestamp.date_naive().to_string()
        } else {
            (point.timestamp.date_naive() - Duration::days(1)).to_string()
        };

        if hour >= 20 || hour < 8 {
            nights.entry(night_key).or_insert_with(Vec::new).push(point);
        }
    }

    // Calculer Tm pour chaque nuit
    for (night_key, night_points) in nights {
        let mut tm_values = HashMap::new();

        for col in &t600_columns {
            let mut values: Vec<f64> = night_points
                .iter()
                .filter_map(|p| p.values.get(col).copied())
                .filter(|v| v.is_finite())
                .collect();

            if !values.is_empty() {
                // Use total_cmp to handle NaN consistently if any slipped through
                values.sort_by(|a, b| b.total_cmp(a));
                let top_values: Vec<f64> = values.iter().take(nb_max_points).copied().collect();
                if !top_values.is_empty() {
                    let tm = top_values.iter().sum::<f64>() / top_values.len() as f64;
                    tm_values.insert(format!("Tm_{}", &col[5..]), tm);
                }
            }
        }

        // Créer timestamp pour la nuit (20h00 du jour)
        if let Ok(night_date) = chrono::NaiveDate::parse_from_str(&night_key, "%Y-%m-%d") {
            let timestamp = night_date.and_hms_opt(20, 0, 0).unwrap();
            results.push(CalculationResult {
                timestamp: DateTime::from_naive_utc_and_offset(timestamp, chrono::Utc),
                values: tm_values,
            });
        }
    }

    results.sort_by_key(|r| r.timestamp);
    results
}

/// Méthode fenêtre glissante
fn calculate_tm_moving_window(t600_data: &[CalculationResult], window_hours: usize) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if t600_data.is_empty() {
        return results;
    }

    let mut t600_columns: Vec<String> = Vec::new();
    if let Some(first_point) = t600_data.first() {
        for key in first_point.values.keys() {
            if key.starts_with("T600_") {
                t600_columns.push(key.clone());
            }
        }
    }

    let window_duration = Duration::hours(window_hours as i64);

    for i in 0..t600_data.len() {
        let current_time = t600_data[i].timestamp;
        let window_start = current_time - window_duration / 2;
        let window_end = current_time + window_duration / 2;

        let mut tm_values = HashMap::new();

        for col in &t600_columns {
            let max_in_window = t600_data
                .iter()
                .filter(|p| p.timestamp >= window_start && p.timestamp <= window_end)
                .filter_map(|p| p.values.get(col).copied())
                .max_by(|a, b| a.partial_cmp(b).unwrap());

            if let Some(max_val) = max_in_window {
                tm_values.insert(format!("Tm_{}", &col[5..]), max_val);
            }
        }

        results.push(CalculationResult {
            timestamp: current_time,
            values: tm_values,
        });
    }

    results
}

/// Méthode pré-aube: utilise la période avant le lever du soleil
fn calculate_tm_predawn(t600_data: &[CalculationResult], start_hour: u32, end_hour: u32) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if t600_data.is_empty() {
        return results;
    }

    let mut t600_columns: Vec<String> = Vec::new();
    if let Some(first_point) = t600_data.first() {
        for key in first_point.values.keys() {
            if key.starts_with("T600_") {
                t600_columns.push(key.clone());
            }
        }
    }

    let mut current_tm: HashMap<String, f64> = HashMap::new();

    for point in t600_data {
        let hour = point.timestamp.hour();

        // Si on est dans la période pré-aube, calculer un nouveau Tm
        if hour >= start_hour && hour < end_hour {
            let date = point.timestamp.date_naive();

            for col in &t600_columns {
                let predawn_max = t600_data
                    .iter()
                    .filter(|p| {
                        p.timestamp.date_naive() == date &&
                        p.timestamp.hour() >= start_hour &&
                        p.timestamp.hour() < end_hour
                    })
                    .filter_map(|p| p.values.get(col).copied())
                    .max_by(|a, b| a.partial_cmp(b).unwrap());

                if let Some(max_val) = predawn_max {
                    current_tm.insert(col.clone(), max_val);
                }
            }
        }

        // Utiliser le Tm courant
        let mut tm_values = HashMap::new();
        for (col, &val) in &current_tm {
            tm_values.insert(format!("Tm_{}", &col[5..]), val);
        }

        results.push(CalculationResult {
            timestamp: point.timestamp,
            values: tm_values,
        });
    }

    results
}

/// Méthode double régression: enveloppe supérieure lissée des maxima nocturnes
fn calculate_tm_double_regression(t600_data: &[CalculationResult], min_points: usize) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if t600_data.is_empty() {
        return results;
    }

    let mut t600_columns: Vec<String> = Vec::new();
    if let Some(first_point) = t600_data.first() {
        for key in first_point.values.keys() {
            if key.starts_with("T600_") {
                t600_columns.push(key.clone());
            }
        }
    }

    // Grouper par nuit et trouver les maxima
    let mut daily_maxima: HashMap<String, Vec<(DateTime<chrono::Utc>, f64)>> = HashMap::new();

    for col in &t600_columns {
        daily_maxima.insert(col.clone(), Vec::new());
    }

    let mut nights: HashMap<String, Vec<&CalculationResult>> = HashMap::new();

    for point in t600_data {
        let hour = point.timestamp.hour();
        let night_key = if hour >= 20 {
            point.timestamp.date_naive().to_string()
        } else {
            (point.timestamp.date_naive() - Duration::days(1)).to_string()
        };

        if hour >= 20 || hour < 8 {
            nights.entry(night_key).or_insert_with(Vec::new).push(point);
        }
    }

    for (night_key, night_points) in &nights {
        if let Ok(night_date) = chrono::NaiveDate::parse_from_str(night_key, "%Y-%m-%d") {
            let timestamp = DateTime::from_naive_utc_and_offset(
                night_date.and_hms_opt(20, 0, 0).unwrap(),
                chrono::Utc
            );

            for col in &t600_columns {
                let max_val = night_points
                    .iter()
                    .filter_map(|p| p.values.get(col).copied())
                    .max_by(|a, b| a.partial_cmp(b).unwrap());

                if let Some(max) = max_val {
                    if let Some(list) = daily_maxima.get_mut(col) {
                        list.push((timestamp, max));
                    }
                }
            }
        }
    }

    // Appliquer double lissage (simplification: moyenne mobile)
    let window = min_points.max(3);

    for (night_key, _) in nights {
        if let Ok(night_date) = chrono::NaiveDate::parse_from_str(&night_key, "%Y-%m-%d") {
            let timestamp = DateTime::from_naive_utc_and_offset(
                night_date.and_hms_opt(20, 0, 0).unwrap(),
                chrono::Utc
            );

            let mut tm_values = HashMap::new();

            for col in &t600_columns {
                if let Some(daily_data) = daily_maxima.get(col) {
                    // Trouver index du point actuel
                    if let Some(idx) = daily_data.iter().position(|(ts, _)| *ts == timestamp) {
                        let start = idx.saturating_sub(window / 2);
                        let end = (idx + window / 2 + 1).min(daily_data.len());

                        let values: Vec<f64> = daily_data[start..end]
                            .iter()
                            .map(|(_, v)| *v)
                            .collect();

                        if !values.is_empty() {
                            let avg = values.iter().sum::<f64>() / values.len() as f64;
                            tm_values.insert(format!("Tm_{}", &col[5..]), avg);
                        }
                    }
                }
            }

            results.push(CalculationResult {
                timestamp,
                values: tm_values,
            });
        }
    }

    results.sort_by_key(|r| r.timestamp);
    results
}

/// Calcule sTm (pente de Tm)
/// 
/// ## Description
/// sTm représente le taux de variation de Tm entre deux jours consécutifs.
/// Permet d'interpoler Tm de manière linéaire pendant la journée.
/// 
/// ## Formule
/// sTm = (Tm_aujourd'hui - Tm_hier) / 24 heures
/// 
/// ## Période d'application
/// Valeurs générées uniquement entre 8h30 et 19h30 (période diurne)
/// 
/// ## Paramètres
/// - `tm_data` : Résultats du calcul Tm
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes sTm_* (pas de 30 minutes)
pub fn calculate_stm(tm_data: &[CalculationResult]) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if tm_data.len() < 2 {
        return results;
    }

    // Trouver les colonnes Tm_
    let mut tm_columns: Vec<String> = Vec::new();
    if let Some(first_point) = tm_data.first() {
        for key in first_point.values.keys() {
            if key.starts_with("Tm_") {
                tm_columns.push(key.clone());
            }
        }
    }

    // Créer une série temporelle complète avec pas de 30 minutes
    if let (Some(first), Some(last)) = (tm_data.first(), tm_data.last()) {
        let mut current_time = first.timestamp;
        let end_time = last.timestamp;

        while current_time <= end_time {
            let hour = current_time.hour();
            let minute = current_time.minute();

            // Remplir seulement entre 8h30 et 19h30
            let in_range = (hour == 8 && minute >= 30) ||
                          (hour > 8 && hour < 19) ||
                          (hour == 19 && minute <= 30);

            if in_range {
                let mut stm_values = HashMap::new();

                // Trouver les valeurs Tm du jour et du jour précédent
                let current_date = current_time.date_naive();

                let today_tm = tm_data.iter().find(|p| p.timestamp.date_naive() == current_date);
                let yesterday_tm = tm_data.iter().find(|p| p.timestamp.date_naive() == current_date - Duration::days(1));

                if let (Some(today), Some(yesterday)) = (today_tm, yesterday_tm) {
                    for col in &tm_columns {
                        if let (Some(&today_val), Some(&yesterday_val)) =
                            (today.values.get(col), yesterday.values.get(col)) {
                            let stm = (today_val - yesterday_val) / 24.0;
                            stm_values.insert(format!("sTm_{}", &col[3..]), stm);
                        }
                    }
                }

                results.push(CalculationResult {
                    timestamp: current_time,
                    values: stm_values,
                });
            }

            current_time = current_time + Duration::minutes(30);
        }
    }

    results
}

/// Calcule Tmi (Tm interpolé)
/// 
/// ## Description
/// Tmi fournit une valeur de Tm pour chaque timestamp en interpolant
/// linéairement entre les valeurs nocturnes.
/// 
/// ## Méthode par période
/// - **00h-8h30** : Tm du jour précédent (constant)
/// - **8h30-19h30** : Tm_hier + (n × sTm) où n = nombre de pas de 30min depuis 8h30
/// - **20h-23h30** : Tm du jour actuel (constant)
/// 
/// ## Paramètres
/// - `tm_data` : Résultats du calcul Tm
/// - `stm_data` : Résultats du calcul sTm
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes Tmi_* (série temporelle complète)
pub fn calculate_tmi(
    tm_data: &[CalculationResult],
    stm_data: &[CalculationResult],
) -> Vec<CalculationResult> {
    let mut results = Vec::new();

    if tm_data.is_empty() {
        return results;
    }

    // Trouver colonnes
    let mut tm_columns: Vec<String> = Vec::new();
    if let Some(first_point) = tm_data.first() {
        for key in first_point.values.keys() {
            if key.starts_with("Tm_") {
                tm_columns.push(key.clone());
            }
        }
    }

    // Pour chaque point de données stm (ou créer série complète)
    if let (Some(first), Some(last)) = (tm_data.first(), tm_data.last()) {
        let mut current_time = first.timestamp;
        let end_time = last.timestamp;

        while current_time <= end_time {
            let hour = current_time.hour();
            let minute = current_time.minute();
            let current_date = current_time.date_naive();

            let mut tmi_values = HashMap::new();

            for col in &tm_columns {
                let suffix = &col[3..]; // Enlever "Tm_"
                let tmi_col = format!("Tmi_{}", suffix);
                let stm_col = format!("sTm_{}", suffix);

                if hour >= 20 || hour == 0 {
                    // Utiliser Tm du jour actuel
                    if let Some(today_tm) = tm_data.iter().find(|p| p.timestamp.date_naive() == current_date) {
                        if let Some(&tm_val) = today_tm.values.get(col) {
                            tmi_values.insert(tmi_col, tm_val);
                        }
                    }
                } else if hour < 8 || (hour == 8 && minute < 30) {
                    // Utiliser Tm du jour précédent
                    let yesterday = current_date - Duration::days(1);
                    if let Some(yesterday_tm) = tm_data.iter().find(|p| p.timestamp.date_naive() == yesterday) {
                        if let Some(&tm_val) = yesterday_tm.values.get(col) {
                            tmi_values.insert(tmi_col, tm_val);
                        }
                    }
                } else {
                    // Entre 8h30 et 19h30: interpolation
                    let yesterday = current_date - Duration::days(1);
                    if let Some(yesterday_tm) = tm_data.iter().find(|p| p.timestamp.date_naive() == yesterday) {
                        if let Some(&base_tm) = yesterday_tm.values.get(col) {
                            // Trouver sTm correspondant
                            if let Some(stm_point) = stm_data.iter()
                                .find(|p| p.timestamp.date_naive() == current_date &&
                                         p.timestamp.hour() == hour &&
                                         p.timestamp.minute() == minute) {
                                if let Some(&stm_val) = stm_point.values.get(&stm_col) {
                                    // Calculer n (nombre de pas de 30min depuis 8h30)
                                    let minutes_since_830 = (hour as i64 - 8) * 60 + minute as i64 - 30;
                                    let n = minutes_since_830 as f64 / 30.0;

                                    let tmi = base_tm + (n * stm_val);
                                    tmi_values.insert(tmi_col, tmi);
                                }
                            }
                        }
                    }
                }
            }

            if !tmi_values.is_empty() {
                results.push(CalculationResult {
                    timestamp: current_time,
                    values: tmi_values,
                });
            }

            current_time = current_time + Duration::minutes(30);
        }
    }

    results
}

/// Calcule K (ratio thermique normalisé)
/// 
/// ## Description
/// K est le ratio entre la différence thermique observée et la température maximale.
/// C'est l'indicateur clé pour calculer le flux de sève.
/// 
/// ## Formule
/// K = (Tmi - T600) / T600
/// 
/// où :
/// - Tmi = température maximale interpolée
/// - T600 = différence thermique mesurée
/// 
/// ## Paramètres
/// - `tmi_data` : Résultats du calcul Tmi
/// - `t600_data` : Résultats du calcul T600
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes k_*
pub fn calculate_k(
    tmi_data: &[CalculationResult],
    t600_data: &[CalculationResult],
) -> Vec<CalculationResult> {
    if tmi_data.is_empty() || t600_data.is_empty() {
        return Vec::new();
    }

    // Créer un HashMap pour accès rapide aux données T600 par timestamp
    let t600_map: HashMap<DateTime<chrono::Utc>, &CalculationResult> = t600_data
        .iter()
        .map(|point| (point.timestamp, point))
        .collect();

    // Paralléliser le calcul de K
    tmi_data
        .par_iter()
        .filter_map(|tmi_point| {
            t600_map.get(&tmi_point.timestamp).map(|t600_point| {
                let k_values: HashMap<String, f64> = tmi_point.values
                    .iter()
                    .filter_map(|(tmi_key, &tmi_val)| {
                        if tmi_key.starts_with("Tmi_") {
                            let suffix = &tmi_key[4..];
                            let t600_key = format!("T600_{}", suffix);

                            t600_point.values.get(&t600_key).and_then(|&t600_val| {
                                if t600_val != 0.0 {
                                    let k = (tmi_val - t600_val) / t600_val;
                                    Some((format!("k_{}", suffix), k))
                                } else {
                                    None
                                }
                            })
                        } else {
                            None
                        }
                    })
                    .collect();

                CalculationResult {
                    timestamp: tmi_point.timestamp,
                    values: k_values,
                }
            })
        })
        .collect()
}

/// Calcule le flux de sève (Sap Flow)
/// 
/// ## Description
/// Calcul final du flux de sève selon la formule empirique de Granier.
/// 
/// ## Formule
/// Js = α × K^β
/// 
/// où :
/// - Js = densité de flux de sève (g·cm⁻²·h⁻¹)
/// - K = ratio thermique normalisé
/// - α = coefficient empirique (typiquement 12.95)
/// - β = exposant empirique (typiquement 1.0 à 1.231)
/// 
/// ## Paramètres
/// - `k_data` : Résultats du calcul K
/// - `alpha` : Coefficient α de la formule
/// - `beta` : Exposant β de la formule
/// 
/// ## Retour
/// Vecteur de résultats avec colonnes sap_flow_*
pub fn calculate_sapflow(
    k_data: &[CalculationResult],
    alpha: f64,
    beta: f64,
) -> Vec<CalculationResult> {
    k_data
        .par_iter()
        .map(|k_point| {
            let sapflow_values: HashMap<String, f64> = k_point.values
                .iter()
                .filter_map(|(k_key, &k_val)| {
                    if k_key.starts_with("k_") {
                        let suffix = &k_key[2..];
                        // Formule: Js = α * K^β
                        let js = alpha * k_val.powf(beta);
                        Some((format!("sap_flow_{}", suffix), js))
                    } else {
                        None
                    }
                })
                .collect();

            CalculationResult {
                timestamp: k_point.timestamp,
                values: sapflow_values,
            }
        })
        .collect()
}
