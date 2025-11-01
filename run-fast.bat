@echo off
echo ========================================
echo TTDProcess Rust - Lancement RAPIDE
echo ========================================
echo.

if exist "target\release\ttdprocess-rust.exe" (
    echo Lancement de l'application optimisee...
    start target\release\ttdprocess-rust.exe
) else (
    echo L'application n'est pas encore compilee en mode release.
    echo Compilation optimisee en cours (cela peut prendre quelques minutes)...
    echo.
    cargo build --release
    if %errorlevel% equ 0 (
        echo.
        echo Compilation terminee! Lancement...
        start target\release\ttdprocess-rust.exe
    ) else (
        echo.
        echo ERREUR de compilation!
        pause
    )
)
