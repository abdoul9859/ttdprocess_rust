#!/usr/bin/env python3
"""
Script de build pour créer l'installateur Windows de TTDProcess
"""

import os
import sys
import subprocess
import shutil
from pathlib import Path

def run_command(command, description, show_output=True):
    """Exécute une commande et affiche le résultat"""
    print(f"\n{'='*60}")
    print(f"🔄 {description}")
    print(f"{'='*60}")
    print(f"Commande: {command}")
    
    try:
        if show_output:
            # Pour PyInstaller, on veut voir la progression en temps réel
            process = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, universal_newlines=True)
            
            # Afficher la sortie en temps réel
            while True:
                output = process.stdout.readline()
                if output == '' and process.poll() is not None:
                    break
                if output:
                    print(output.strip())
            
            return_code = process.poll()
            if return_code == 0:
                print("✅ Succès!")
                return True
            else:
                print(f"❌ Erreur! Code de retour: {return_code}")
                return False
        else:
            # Pour les autres commandes, garder le comportement original
            result = subprocess.run(command, shell=True, check=True, capture_output=True, text=True)
            print("✅ Succès!")
            if result.stdout:
                print("Sortie:", result.stdout)
            return True
    except subprocess.CalledProcessError as e:
        print("❌ Erreur!")
        print("Code de retour:", e.returncode)
        if e.stdout:
            print("Sortie:", e.stdout)
        if e.stderr:
            print("Erreur:", e.stderr)
        return False
    except KeyboardInterrupt:
        print("\n⚠️  Processus interrompu par l'utilisateur")
        return False

def download_nsis():
    """Télécharge et installe NSIS automatiquement"""
    print("📥 Téléchargement et installation de NSIS...")
    
    import urllib.request
    import zipfile
    import tempfile
    
    # URL de téléchargement de NSIS (version portable)
    nsis_url = "https://sourceforge.net/projects/nsis/files/NSIS%203/3.08/nsis-3.08-setup.exe/download"
    nsis_portable_url = "https://sourceforge.net/projects/nsis/files/NSIS%203/3.08/nsis-3.08.zip/download"
    
    try:
        # Créer un dossier temporaire
        temp_dir = tempfile.mkdtemp()
        nsis_zip = os.path.join(temp_dir, "nsis.zip")
        nsis_dir = os.path.join(temp_dir, "nsis")
        
        print("Téléchargement de NSIS portable...")
        urllib.request.urlretrieve(nsis_portable_url, nsis_zip)
        
        print("Extraction de NSIS...")
        with zipfile.ZipFile(nsis_zip, 'r') as zip_ref:
            zip_ref.extractall(temp_dir)
        
        # Trouver le dossier NSIS extrait
        for item in os.listdir(temp_dir):
            if item.startswith("nsis") and os.path.isdir(os.path.join(temp_dir, item)):
                nsis_dir = os.path.join(temp_dir, item)
                break
        
        # Copier NSIS vers un dossier permanent
        nsis_install_dir = r"C:\NSIS"
        if os.path.exists(nsis_install_dir):
            shutil.rmtree(nsis_install_dir)
        
        shutil.copytree(nsis_dir, nsis_install_dir)
        
        # Nettoyer les fichiers temporaires
        shutil.rmtree(temp_dir)
        
        print(f"✅ NSIS installé dans: {nsis_install_dir}")
        return True
        
    except Exception as e:
        print(f"❌ Erreur lors de l'installation de NSIS: {e}")
        return False

def check_requirements():
    """Vérifie que les dépendances sont installées"""
    print("🔍 Vérification des dépendances...")
    
    # Vérifier PyInstaller
    try:
        import PyInstaller
        print("✅ PyInstaller installé")
    except ImportError:
        print("❌ PyInstaller non installé. Installation...")
        if not run_command("pip install pyinstaller", "Installation de PyInstaller"):
            return False
    
    # Vérifier NSIS
    nsis_paths = [
        r"C:\Program Files (x86)\NSIS\makensis.exe",
        r"C:\Program Files\NSIS\makensis.exe",
        r"C:\NSIS\makensis.exe"
    ]
    
    nsis_found = False
    nsis_path = None
    for path in nsis_paths:
        if os.path.exists(path):
            print(f"✅ NSIS trouvé: {path}")
            nsis_found = True
            nsis_path = path
            break
    
    if not nsis_found:
        print("⚠️  NSIS non trouvé. Tentative d'installation automatique...")
        if download_nsis():
            nsis_path = r"C:\NSIS\makensis.exe"
            if os.path.exists(nsis_path):
                print(f"✅ NSIS installé avec succès: {nsis_path}")
                nsis_found = True
            else:
                print("❌ Échec de l'installation de NSIS")
                NSIS_AVAILABLE = False
        else:
            print("❌ Impossible d'installer NSIS automatiquement.")
            print("   Veuillez installer NSIS manuellement depuis https://nsis.sourceforge.io/")
            NSIS_AVAILABLE = False
    else:
        NSIS_AVAILABLE = True
    
    if nsis_found:
        NSIS_AVAILABLE = True
        # Ajouter NSIS au PATH pour cette session
        nsis_dir = os.path.dirname(nsis_path)
        current_path = os.environ.get('PATH', '')
        if nsis_dir not in current_path:
            os.environ['PATH'] = f"{nsis_dir};{current_path}"
    
    return True

def clean_build_dirs():
    """Nettoie les répertoires de build"""
    print("\n🧹 Nettoyage des répertoires de build...")
    
    dirs_to_clean = ['build', 'dist', '__pycache__']
    for dir_name in dirs_to_clean:
        if os.path.exists(dir_name):
            shutil.rmtree(dir_name)
            print(f"✅ Supprimé: {dir_name}")
    
    # Nettoyer les fichiers .pyc
    for root, dirs, files in os.walk('.'):
        for file in files:
            if file.endswith('.pyc'):
                os.remove(os.path.join(root, file))
        # Supprimer les dossiers __pycache__
        for dir_name in dirs[:]:
            if dir_name == '__pycache__':
                shutil.rmtree(os.path.join(root, dir_name))
                dirs.remove(dir_name)

def build_executable():
    """Construit l'exécutable avec PyInstaller"""
    print("\n🔨 Construction de l'exécutable...")
    
    # Commande PyInstaller
    pyinstaller_cmd = [
        "pyinstaller",
        "--onefile",  # Un seul fichier exécutable
        "--windowed",  # Pas de console
        "--name=TTDProcess",
        "--icon=icon.ico" if os.path.exists("icon.ico") else "",
        "--add-data=sapflow_config.json;.",
        "--hidden-import=PyQt5.QtCore",
        "--hidden-import=PyQt5.QtGui", 
        "--hidden-import=PyQt5.QtWidgets",
        "--hidden-import=pandas",
        "--hidden-import=numpy",
        "--hidden-import=openpyxl",
        "--hidden-import=xlsxwriter",
        "--hidden-import=matplotlib",
        "--hidden-import=seaborn",
        "--hidden-import=scipy",
        "--hidden-import=sklearn",
        "--hidden-import=multiprocessing",
        "--hidden-import=concurrent.futures",
        "run_gui.py"
    ]
    
    # Filtrer les arguments vides
    pyinstaller_cmd = [arg for arg in pyinstaller_cmd if arg]
    
    return run_command(" ".join(pyinstaller_cmd), "Construction de l'exécutable avec PyInstaller", show_output=True)

def create_icon():
    """Crée une icône simple si elle n'existe pas"""
    if not os.path.exists("icon.ico"):
        print("\n🎨 Création d'une icône simple...")
        # Créer un fichier d'icône basique (placeholder)
        # En production, vous devriez avoir une vraie icône
        print("⚠️  Aucune icône trouvée. L'exécutable utilisera l'icône par défaut.")

def build_installer():
    """Construit l'installateur NSIS"""
    print("\n📦 Construction de l'installateur...")
    
    # Vérifier que l'exécutable existe
    exe_path = "dist/TTDProcess.exe"
    if not os.path.exists(exe_path):
        print(f"❌ L'exécutable {exe_path} n'existe pas!")
        return False
    
    # Créer le répertoire de distribution
    dist_dir = "dist/TTDProcess"
    if os.path.exists(dist_dir):
        shutil.rmtree(dist_dir)
    os.makedirs(dist_dir, exist_ok=True)
    
    # Copier l'exécutable
    shutil.copy2(exe_path, dist_dir)
    print(f"✅ Exécutable copié vers {dist_dir}")
    
    # Copier les fichiers de configuration
    config_files = ["sapflow_config.json"]
    for config_file in config_files:
        if os.path.exists(config_file):
            shutil.copy2(config_file, dist_dir)
            print(f"✅ Fichier de configuration copié: {config_file}")
    
    # Copier la documentation
    if os.path.exists("docs"):
        shutil.copytree("docs", os.path.join(dist_dir, "docs"))
        print("✅ Documentation copiée")
    
    # Créer des icônes et images pour l'installateur si elles n'existent pas
    create_installer_assets()
    
    # Compiler l'installateur NSIS si disponible
    if NSIS_AVAILABLE:
        print("🔨 Compilation de l'installateur Windows...")
        nsis_cmd = f'makensis "TTDProcess.nsi"'
        success = run_command(nsis_cmd, "Compilation de l'installateur NSIS", show_output=True)
        
        if success and os.path.exists("dist/TTDProcess-Setup.exe"):
            print("✅ Installateur créé avec succès!")
            print(f"📁 Fichier: dist/TTDProcess-Setup.exe")
            print(f"📋 Taille: {os.path.getsize('dist/TTDProcess-Setup.exe') / (1024*1024):.1f} MB")
            return True
        else:
            print("❌ Échec de la compilation de l'installateur")
            return False
    else:
        print("⚠️  NSIS non disponible. L'exécutable est prêt dans dist/TTDProcess/")
        print("   Vous pouvez distribuer le dossier TTDProcess ou installer NSIS pour créer un installateur.")
        return True

def create_installer_assets():
    """Crée les assets nécessaires pour l'installateur (icônes, images)"""
    print("🎨 Création des assets pour l'installateur...")
    
    # Créer une icône simple si elle n'existe pas
    if not os.path.exists("icon.ico"):
        print("⚠️  Aucune icône trouvée. L'installateur utilisera l'icône par défaut.")
    
    # Créer des images pour l'installateur si elles n'existent pas
    if not os.path.exists("header.bmp"):
        print("⚠️  Image d'en-tête manquante. L'installateur utilisera l'image par défaut.")
    
    if not os.path.exists("wizard.bmp"):
        print("⚠️  Image d'assistant manquante. L'installateur utilisera l'image par défaut.")

def main():
    """Fonction principale"""
    print("🚀 Construction de l'installateur TTDProcess")
    print("=" * 60)
    
    # Variable globale pour NSIS
    global NSIS_AVAILABLE
    NSIS_AVAILABLE = False
    
    # Vérifier les dépendances
    if not check_requirements():
        print("\n❌ Dépendances manquantes. Arrêt du build.")
        return False
    
    # Nettoyer les répertoires
    clean_build_dirs()
    
    # Créer l'icône si nécessaire
    create_icon()
    
    # Construire l'exécutable
    if not build_executable():
        print("\n❌ Échec de la construction de l'exécutable.")
        return False
    
    # Construire l'installateur
    if not build_installer():
        print("\n❌ Échec de la construction de l'installateur.")
        return False
    
    print("\n" + "=" * 60)
    if NSIS_AVAILABLE:
        print("🎉 INSTALLATEUR CRÉÉ AVEC SUCCÈS!")
        print("=" * 60)
        print("📁 Fichier d'installation: dist/TTDProcess-Setup.exe")
        if os.path.exists('dist/TTDProcess-Setup.exe'):
            print("📋 Taille:", f"{os.path.getsize('dist/TTDProcess-Setup.exe') / (1024*1024):.1f} MB")
        print("\n✨ Vous pouvez maintenant distribuer TTDProcess-Setup.exe")
    else:
        print("🎉 EXÉCUTABLE CRÉÉ AVEC SUCCÈS!")
        print("=" * 60)
        print("📁 Dossier d'application: dist/TTDProcess/")
        print("📋 Exécutable: dist/TTDProcess/TTDProcess.exe")
        if os.path.exists('dist/TTDProcess/TTDProcess.exe'):
            print("📋 Taille:", f"{os.path.getsize('dist/TTDProcess/TTDProcess.exe') / (1024*1024):.1f} MB")
        print("\n✨ Vous pouvez distribuer le dossier TTDProcess/")
        print("   Pour créer un installateur, installez NSIS et relancez ce script.")
    
    return True

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
