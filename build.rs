#[cfg(windows)]
fn main() {
    use std::fs::File;
    use std::io::Write;
    use std::path::PathBuf;

    // Génère un ICO multi-tailles avec une simple "feuille" stylisée (dégradé vert)
    let sizes = [16u32, 32, 48, 64, 128, 256];
    let mut icon_dir = ico::IconDir::new(ico::ResourceType::Icon);
    for sz in sizes {
        let mut rgba: Vec<u8> = vec![0; (sz * sz * 4) as usize];
        let c = (sz as i32) / 2;
        let r = (sz as i32) / 2 - (sz as i32) / 10; // rayon
        for y in 0..(sz as i32) {
            for x in 0..(sz as i32) {
                let dx = x - c;
                let dy = y - c;
                // Forme ovale
                let inside = (dx * dx) * 5 + (dy * dy) < r * r * 4;
                let idx = ((y as u32 * sz + x as u32) * 4) as usize;
                if inside {
                    // dégradé vert
                    let g = (200 - ((dx.abs() + dy.abs()) as u32 * 2).min(180)) as u8;
                    rgba[idx + 0] = 30;       // R
                    rgba[idx + 1] = g;        // G
                    rgba[idx + 2] = 60;       // B
                    rgba[idx + 3] = 255;      // A
                } else {
                    rgba[idx + 0] = 0;
                    rgba[idx + 1] = 0;
                    rgba[idx + 2] = 0;
                    rgba[idx + 3] = 0;        // transparent
                }
            }
        }

        let icon_image = ico::IconImage::from_rgba_data(sz, sz, rgba);
        let entry = ico::IconDirEntry::encode(&icon_image).expect("encode ico entry");
        icon_dir.add_entry(entry);
    }

    // Ecrire le .ico dans OUT_DIR
    let out_dir = std::env::var("OUT_DIR").expect("OUT_DIR non défini");
    let icon_path: PathBuf = PathBuf::from(out_dir).join("app.ico");
    let mut f = File::create(&icon_path).expect("création app.ico");
    icon_dir.write(&mut f).expect("écriture app.ico");
    let _ = f.flush();

    // Intégrer l'icône dans les ressources de l'exécutable
    let mut res = winres::WindowsResource::new();
    res.set_icon(icon_path.to_str().expect("chemin icône"));
    res.compile().expect("compilation ressources Windows");
}

#[cfg(not(windows))]
fn main() {}
