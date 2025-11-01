@echo off
echo ========================================
echo TTDProcess Rust - Lancement
echo ========================================
echo.

if exist "target\release\ttdprocess-rust.exe" (
    echo Lancement de l'application...
    start target\release\ttdprocess-rust.exe
) else (
    echo L'application n'est pas encore compilee.
    echo Compilation en cours...
    cargo run --release
)
