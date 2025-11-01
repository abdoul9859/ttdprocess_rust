@echo off
echo ========================================
echo Construction de l'installateur TTDProcess
echo ========================================

REM Vérifier si Python est installé
python --version >nul 2>&1
if errorlevel 1 (
    echo ERREUR: Python n'est pas installé ou pas dans le PATH
    pause
    exit /b 1
)

REM Exécuter le script de build
echo Lancement du script de construction...
python build_installer.py

if errorlevel 1 (
    echo.
    echo ERREUR: La construction a échoué
    pause
    exit /b 1
)

echo.
echo ========================================
echo Construction terminée avec succès!
echo ========================================
echo.
echo L'installateur se trouve dans: dist\TTDProcess-Setup.exe
echo.
pause

