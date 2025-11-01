@echo off
echo ========================================
echo TTDProcess Rust - Compilation
echo ========================================
echo.

echo Verification de Rust...
rustc --version
if %errorlevel% neq 0 (
    echo ERREUR: Rust n'est pas installe.
    echo Installez Rust depuis https://rustup.rs/
    pause
    exit /b 1
)

echo.
echo Compilation en mode release...
cargo build --release

if %errorlevel% equ 0 (
    echo.
    echo ========================================
    echo Compilation reussie!
    echo ========================================
    echo.
    echo L'executable se trouve dans: target\release\ttdprocess-rust.exe
    echo.
    echo Voulez-vous lancer l'application? (O/N)
    set /p launch=
    if /i "%launch%"=="O" (
        echo.
        echo Lancement de l'application...
        start target\release\ttdprocess-rust.exe
    )
) else (
    echo.
    echo ========================================
    echo ERREUR de compilation!
    echo ========================================
    pause
    exit /b 1
)

pause
