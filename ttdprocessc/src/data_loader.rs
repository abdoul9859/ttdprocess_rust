use std::fs::File;
use std::path::Path;

pub struct DataFile {
    pub rows: Vec<Vec<String>>,
    pub columns: usize,
    pub sheet_names: Vec<String>,
}

#[allow(dead_code)]
pub fn get_excel_sheets(path: &str) -> Result<Vec<String>, Box<dyn std::error::Error>> {
    use calamine::{Reader, open_workbook_auto};
    let path = Path::new(path);
    let workbook = open_workbook_auto(path)?;
    Ok(workbook.sheet_names().to_vec())
}

pub fn load_file_preview(path: &str, sheet_index: Option<usize>) -> Result<DataFile, Box<dyn std::error::Error>> {
    let path_obj = Path::new(path);
    let extension = path_obj
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_lowercase();

    match extension.as_str() {
        "csv" => load_csv(path_obj),
        "xlsx" | "xls" => load_excel(path_obj, sheet_index),
        _ => Err("Format de fichier non supporté".into()),
    }
}

fn load_csv(path: &Path) -> Result<DataFile, Box<dyn std::error::Error>> {
    let file = File::open(path)?;
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(false)
        .from_reader(file);

    let mut rows = Vec::new();
    let mut max_columns = 0;

    for result in reader.records() {
        let record = result?;
        let row: Vec<String> = record.iter().map(|s| s.to_string()).collect();
        max_columns = max_columns.max(row.len());
        rows.push(row);
    }

    Ok(DataFile {
        rows,
        columns: max_columns,
        sheet_names: vec![],
    })
}

fn load_excel(path: &Path, sheet_index: Option<usize>) -> Result<DataFile, Box<dyn std::error::Error>> {
    use calamine::{Reader, open_workbook_auto};
    use chrono::{NaiveDate, Duration};

    let mut workbook = open_workbook_auto(path)?;

    let sheet_names = workbook.sheet_names().to_vec();
    if sheet_names.is_empty() {
        return Err("Aucune feuille trouvée dans le fichier Excel".into());
    }

    let index = sheet_index.unwrap_or(0);
    if index >= sheet_names.len() {
        return Err("Index de feuille invalide".into());
    }

    let sheet_name = &sheet_names[index];

    if let Ok(range) = workbook.worksheet_range(sheet_name) {
        let mut rows = Vec::new();
        let mut max_columns = 0;

        // Date de référence Excel (1900-01-01 mais Excel a un bug, on utilise 1899-12-30)
        let excel_epoch = NaiveDate::from_ymd_opt(1899, 12, 30).unwrap();

        // Première passe: détecter les colonnes qui sont des timestamps
        let mut timestamp_columns = std::collections::HashSet::new();
        let all_rows: Vec<_> = range.rows().collect();

        // Analyser la première ligne (header) pour identifier les colonnes timestamp
        if !all_rows.is_empty() {
            for (col_idx, cell) in all_rows[0].iter().enumerate() {
                let header = format!("{}", cell).to_uppercase();
                if header.contains("TIMESTAMP") || header.contains("TIME") ||
                   header.contains("DATE") || header.contains("RECORD") {
                    timestamp_columns.insert(col_idx);
                }
            }
        }

        for row in all_rows {
            let string_row: Vec<String> = row
                .iter()
                .enumerate()
                .map(|(col_idx, cell)| {
                    // Convertir en String
                    let cell_str = format!("{}", cell);

                    // Seulement convertir les colonnes identifiées comme timestamps
                    if timestamp_columns.contains(&col_idx) {
                        // Essayer de parser comme nombre
                        if let Ok(num) = cell_str.parse::<f64>() {
                            // Les dates Excel sont des nombres > 1 (1 = 1899-12-31)
                            // Les dates raisonnables (1900-2100) sont entre 1 et 75000
                            if num >= 1.0 && num < 100000.0 {
                                // Probablement une date Excel (nombre de jours depuis 1899-12-30)
                                let days = num.floor() as i64;
                                let fraction = num - num.floor();

                                if let Some(date) = excel_epoch.checked_add_signed(Duration::days(days)) {
                                    // Calculer les heures, minutes, secondes depuis la fraction
                                    let total_seconds = (fraction * 86400.0).round() as i64;
                                    let hours = total_seconds / 3600;
                                    let minutes = (total_seconds % 3600) / 60;
                                    let seconds = total_seconds % 60;

                                    return format!("{} {:02}:{:02}:{:02}",
                                        date.format("%Y-%m-%d"), hours, minutes, seconds);
                                }
                            }
                        }
                    }

                    // Sinon, retourner la valeur telle quelle
                    cell_str
                })
                .collect();
            max_columns = max_columns.max(string_row.len());
            rows.push(string_row);
        }

        Ok(DataFile {
            rows,
            columns: max_columns,
            sheet_names: sheet_names.clone(),
        })
    } else {
        Err("Impossible de lire la feuille Excel".into())
    }
}
