use calamine::{open_workbook, Reader, Xlsx, Data};
use polars::prelude::*;
use anyhow::{Result, Context};
use std::path::Path;

/// Charge un fichier Excel et retourne un DataFrame Polars
pub fn load_excel_file(
    file_path: &str,
    sheet_name: Option<&str>,
    header_row: usize,
    skip_before: usize,
    skip_between: usize,
    skip_after: usize,
) -> Result<DataFrame> {
    let path = Path::new(file_path);
    
    if !path.exists() {
        anyhow::bail!("Le fichier n'existe pas: {}", file_path);
    }

    let mut workbook: Xlsx<_> = open_workbook(path)
        .context("Impossible d'ouvrir le fichier Excel")?;

    // Sélectionner la feuille
    let sheet_name = if let Some(name) = sheet_name {
        name.to_string()
    } else {
        workbook
            .sheet_names()
            .first()
            .context("Le fichier Excel ne contient aucune feuille")?
            .clone()
    };

    let range = workbook
        .worksheet_range(&sheet_name)
        .context(format!("Impossible de lire la feuille: {}", sheet_name))?;

    // Extraire les données
    let mut rows: Vec<Vec<String>> = Vec::new();
    let mut header: Vec<String> = Vec::new();
    
    let total_rows = range.height();
    let end_row = if skip_after > 0 {
        total_rows.saturating_sub(skip_after)
    } else {
        total_rows
    };

    for (row_idx, row) in range.rows().enumerate() {
        // Ignorer les lignes avant l'en-tête
        if row_idx < skip_before {
            continue;
        }
        
        // Ignorer les lignes après la fin
        if row_idx >= end_row {
            break;
        }

        let row_data: Vec<String> = row
            .iter()
            .map(|cell| cell_to_string(cell))
            .collect();

        let header_idx = skip_before + header_row;
        let start_data_idx = header_idx + 1 + skip_between;

        if row_idx == header_idx {
            header = row_data;
        } else if row_idx >= start_data_idx {
            rows.push(row_data);
        }
    }

    // Vérifier qu'on a des données
    if header.is_empty() {
        anyhow::bail!("Aucun en-tête trouvé dans le fichier");
    }

    if rows.is_empty() {
        anyhow::bail!("Aucune donnée trouvée dans le fichier");
    }

    // Convertir en DataFrame Polars
    if header.is_empty() || rows.is_empty() {
        anyhow::bail!("Données vides après extraction");
    }
    
    let df = create_dataframe_from_rows(&header, &rows)?;

    Ok(df)
}

/// Convertit une cellule Excel en String
fn cell_to_string(cell: &Data) -> String {
    match cell {
        Data::Int(i) => i.to_string(),
        Data::Float(f) => f.to_string(),
        Data::String(s) => s.clone(),
        Data::Bool(b) => b.to_string(),
        Data::DateTime(dt) => format!("{}", dt),
        Data::Error(e) => format!("ERROR: {:?}", e),
        Data::Empty => String::new(),
        Data::DateTimeIso(s) => s.clone(),
        Data::DurationIso(s) => s.clone(),
    }
}

/// Convertit une date Excel (nombre de jours depuis 1900) en chaîne de date
fn excel_date_to_string(excel_date: f64) -> String {
    use chrono::{NaiveDate, Duration};
    
    // Excel compte les jours depuis le 1er janvier 1900
    // Mais il y a un bug dans Excel: il considère 1900 comme une année bissextile
    // Donc on doit ajuster
    let base_date = NaiveDate::from_ymd_opt(1899, 12, 30).unwrap();
    
    // Séparer la partie entière (jours) et décimale (fraction de jour)
    let days = excel_date.floor() as i64;
    let fraction = excel_date - excel_date.floor();
    
    // Calculer la date
    let date = base_date + Duration::days(days);
    
    // Calculer l'heure à partir de la fraction
    let total_seconds = (fraction * 86400.0).round() as i64;
    let hours = total_seconds / 3600;
    let minutes = (total_seconds % 3600) / 60;
    let seconds = total_seconds % 60;
    
    // Format: YYYY-MM-DD HH:MM:SS
    format!("{} {:02}:{:02}:{:02}", date.format("%Y-%m-%d"), hours, minutes, seconds)
}

/// Crée un DataFrame à partir de lignes de données
fn create_dataframe_from_rows(header: &[String], rows: &[Vec<String>]) -> Result<DataFrame> {
    if header.is_empty() {
        anyhow::bail!("En-tête vide");
    }
    
    if rows.is_empty() {
        anyhow::bail!("Aucune ligne de données");
    }

    let num_rows = rows.len();
    let mut series_vec: Vec<Series> = Vec::new();

    for (col_idx, col_name) in header.iter().enumerate() {
        // Ignorer les colonnes avec des noms vides
        if col_name.trim().is_empty() {
            continue;
        }
        
        let col_data: Vec<String> = rows
            .iter()
            .map(|row| {
                row.get(col_idx)
                    .cloned()
                    .unwrap_or_default()
            })
            .collect();

        // Vérifier que toutes les colonnes ont la même longueur
        if col_data.len() != num_rows {
            anyhow::bail!(
                "Colonne '{}' a {} valeurs au lieu de {}",
                col_name,
                col_data.len(),
                num_rows
            );
        }

        // Essayer de détecter le type de données
        let series = if col_name.to_uppercase() == "TIMESTAMP" {
            // Colonne TIMESTAMP - convertir en timestamps (microsecondes depuis epoch)
            let timestamps: Vec<Option<i64>> = col_data
                .iter()
                .map(|s| {
                    let trimmed = s.trim();
                    if trimmed.is_empty() {
                        None
                    } else if let Ok(excel_date) = trimmed.parse::<f64>() {
                        // Convertir la date Excel en timestamp
                        let date_str = excel_date_to_string(excel_date);
                        parse_datetime_flexible(&date_str)
                    } else {
                        // Parser la chaîne de date
                        parse_datetime_flexible(trimmed)
                    }
                })
                .collect();
            
            // Créer une série datetime
            let ts_series = Series::new(col_name, timestamps);
            ts_series.cast(&DataType::Datetime(TimeUnit::Microseconds, None)).unwrap_or(ts_series)
        } else if is_datetime_column(&col_data) {
            // Autre colonne datetime
            Series::new(col_name, col_data.clone())
        } else if is_numeric_column(&col_data) {
            // Colonne numérique
            let numeric_data: Vec<Option<f64>> = col_data
                .iter()
                .map(|s| {
                    let trimmed = s.trim();
                    if trimmed.is_empty() {
                        None
                    } else {
                        trimmed.parse::<f64>().ok()
                    }
                })
                .collect();
            Series::new(col_name, numeric_data)
        } else {
            // Colonne string
            Series::new(col_name, col_data)
        };

        series_vec.push(series);
    }
    
    if series_vec.is_empty() {
        anyhow::bail!("Aucune colonne valide trouvée");
    }

    let col_names: Vec<String> = series_vec.iter().map(|s| s.name().to_string()).collect();
    
    DataFrame::new(series_vec).map_err(|e| {
        anyhow::anyhow!(
            "Erreur lors de la création du DataFrame: {}. Colonnes: {:?}",
            e,
            col_names
        )
    })
}

/// Vérifie si une colonne contient des données numériques
fn is_numeric_column(data: &[String]) -> bool {
    let numeric_count = data
        .iter()
        .filter(|s| !s.is_empty())
        .filter(|s| s.parse::<f64>().is_ok())
        .count();

    let non_empty_count = data.iter().filter(|s| !s.is_empty()).count();

    non_empty_count > 0 && numeric_count as f64 / non_empty_count as f64 > 0.8
}

/// Vérifie si une colonne contient des dates/heures
fn is_datetime_column(data: &[String]) -> bool {
    let datetime_count = data
        .iter()
        .filter(|s| !s.is_empty())
        .filter(|s| parse_datetime_flexible(s).is_some())
        .count();

    let non_empty_count = data.iter().filter(|s| !s.is_empty()).count();

    non_empty_count > 0 && datetime_count as f64 / non_empty_count as f64 > 0.8
}

/// Parse une date/heure avec plusieurs formats possibles
fn parse_datetime_flexible(s: &str) -> Option<i64> {
    let formats = vec![
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ];

    for format in formats {
        if let Ok(dt) = chrono::NaiveDateTime::parse_from_str(s, format) {
            return Some(dt.and_utc().timestamp() * 1_000_000);
        }
    }

    None
}

/// Obtient la liste des feuilles d'un fichier Excel
pub fn get_sheet_names(file_path: &str) -> Result<Vec<String>> {
    let path = Path::new(file_path);
    
    if !path.exists() {
        anyhow::bail!("Le fichier n'existe pas: {}", file_path);
    }

    let workbook: Xlsx<_> = open_workbook(path)
        .context("Impossible d'ouvrir le fichier Excel")?;

    Ok(workbook.sheet_names().to_vec())
}

/// Prévisualise les premières lignes d'un fichier Excel
pub fn preview_excel_file(
    file_path: &str,
    sheet_name: Option<&str>,
    num_rows: usize,
) -> Result<Vec<Vec<String>>> {
    let path = Path::new(file_path);
    
    if !path.exists() {
        anyhow::bail!("Le fichier n'existe pas: {}", file_path);
    }

    let mut workbook: Xlsx<_> = open_workbook(path)
        .context("Impossible d'ouvrir le fichier Excel")?;

    let sheet_name = if let Some(name) = sheet_name {
        name.to_string()
    } else {
        workbook
            .sheet_names()
            .first()
            .context("Le fichier Excel ne contient aucune feuille")?
            .clone()
    };

    let range = workbook
        .worksheet_range(&sheet_name)
        .context(format!("Impossible de lire la feuille: {}", sheet_name))?;

    let mut preview: Vec<Vec<String>> = Vec::new();

    for (idx, row) in range.rows().enumerate() {
        if idx >= num_rows {
            break;
        }

        let row_data: Vec<String> = row
            .iter()
            .map(|cell| {
                let cell_str = cell_to_string(cell);
                
                // Essayer de convertir les nombres qui ressemblent à des dates Excel
                // (nombres entre 40000 et 50000 qui correspondent à 2009-2036)
                if let Ok(num) = cell_str.trim().parse::<f64>() {
                    if num > 40000.0 && num < 50000.0 {
                        // C'est probablement une date Excel
                        excel_date_to_string(num)
                    } else {
                        cell_str
                    }
                } else {
                    cell_str
                }
            })
            .collect();

        preview.push(row_data);
    }

    Ok(preview)
}

/// Exporte un DataFrame vers un fichier Excel
#[allow(dead_code)]
pub fn export_to_excel(df: &DataFrame, file_path: &str) -> Result<()> {
    use rust_xlsxwriter::*;

    let mut workbook = Workbook::new();
    let worksheet = workbook.add_worksheet();

    // Écrire les en-têtes
    for (col_idx, col_name) in df.get_column_names().iter().enumerate() {
        worksheet.write_string(0, col_idx as u16, *col_name)?;
    }

    // Écrire les données
    for row_idx in 0..df.height() {
        for (col_idx, series) in df.get_columns().iter().enumerate() {
            let value = series.get(row_idx).unwrap();
            
            match value {
                AnyValue::Float64(f) => {
                    worksheet.write_number((row_idx + 1) as u32, col_idx as u16, f)?;
                }
                AnyValue::Int64(i) => {
                    worksheet.write_number((row_idx + 1) as u32, col_idx as u16, i as f64)?;
                }
                AnyValue::String(s) => {
                    worksheet.write_string((row_idx + 1) as u32, col_idx as u16, s)?;
                }
                _ => {
                    worksheet.write_string((row_idx + 1) as u32, col_idx as u16, &format!("{:?}", value))?;
                }
            }
        }
    }

    workbook.save(file_path)?;

    Ok(())
}

/// Exporte un DataFrame vers un fichier CSV
pub fn export_to_csv(df: &DataFrame, file_path: &str) -> Result<()> {
    let mut file = std::fs::File::create(file_path)?;
    let mut df_mut = df.clone();
    CsvWriter::new(&mut file)
        .include_header(true)
        .with_separator(b',')
        .finish(&mut df_mut)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_is_numeric_column() {
        let data = vec!["1.5".to_string(), "2.3".to_string(), "3.7".to_string()];
        assert!(is_numeric_column(&data));

        let data = vec!["abc".to_string(), "def".to_string()];
        assert!(!is_numeric_column(&data));
    }

    #[test]
    fn test_parse_datetime_flexible() {
        let result = parse_datetime_flexible("2020-01-01 12:00:00");
        assert!(result.is_some());

        let result = parse_datetime_flexible("not a date");
        assert!(result.is_none());
    }
}
