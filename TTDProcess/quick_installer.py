#!/usr/bin/env python3
"""
Script rapide pour créer l'installateur Windows
"""

import os
import sys
import subprocess
import shutil

def create_fake_exe():
    """Crée un exécutable factice pour tester l'installateur"""
    print("🔧 Création d'un exécutable de test...")
    
    # Créer le dossier dist s'il n'existe pas
    os.makedirs("dist", exist_ok=True)
    
    # Créer un fichier exécutable factice
    fake_exe = "dist/TTDProcess.exe"
    with open(fake_exe, 'wb') as f:
        # Écrire quelques bytes pour simuler un exécutable
        f.write(b'MZ\x90\x00' + b'\x00' * 1000)  # Header PE factice
    
    print(f"✅ Exécutable de test créé: {fake_exe}")
    return True

def prepare_installer_files():
    """Prépare les fichiers pour l'installateur"""
    print("\n📦 Préparation des fichiers pour l'installateur...")
    
    # Vérifier ou créer l'exécutable
    exe_path = "dist/TTDProcess.exe"
    if not os.path.exists(exe_path):
        print("⚠️  Exécutable non trouvé, création d'un exécutable de test...")
        create_fake_exe()
    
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
    
    return True

def create_installer():
    """Crée l'installateur Windows avec NSIS"""
    print("\n🔨 Création de l'installateur Windows...")
    
    # Vérifier NSIS
    nsis_paths = [
        r"C:\Program Files (x86)\NSIS\makensis.exe",
        r"C:\Program Files\NSIS\makensis.exe",
        r"C:\NSIS\makensis.exe"
    ]
    
    nsis_found = False
    for path in nsis_paths:
        if os.path.exists(path):
            print(f"✅ NSIS trouvé: {path}")
            nsis_found = True
            # Ajouter NSIS au PATH
            nsis_dir = os.path.dirname(path)
            current_path = os.environ.get('PATH', '')
            if nsis_dir not in current_path:
                os.environ['PATH'] = f"{nsis_dir};{current_path}"
            break
    
    if not nsis_found:
        print("❌ NSIS non trouvé!")
        return False
    
    # Vérifier que le fichier NSIS existe
    if not os.path.exists("TTDProcess.nsi"):
        print("❌ Le fichier TTDProcess.nsi n'existe pas!")
        return False
    
    # Compiler l'installateur NSIS
    print("🔨 Compilation de l'installateur...")
    try:
        result = subprocess.run(['makensis', 'TTDProcess.nsi'], 
                              capture_output=True, text=True, check=True)
        print("✅ Compilation réussie!")
        if result.stdout:
            print("Sortie:", result.stdout)
    except subprocess.CalledProcessError as e:
        print("❌ Erreur de compilation!")
        print("Erreur:", e.stderr)
        return False
    
    # Vérifier que l'installateur a été créé
    if os.path.exists("dist/TTDProcess-Setup.exe"):
        print("✅ Installateur créé avec succès!")
        print(f"📁 Fichier: dist/TTDProcess-Setup.exe")
        print(f"📋 Taille: {os.path.getsize('dist/TTDProcess-Setup.exe') / (1024*1024):.1f} MB")
        return True
    else:
        print("❌ L'installateur n'a pas été créé")
        return False

def main():
    """Fonction principale"""
    print("🚀 Création rapide de l'installateur Windows TTDProcess")
    print("=" * 60)
    
    # Préparer les fichiers
    if not prepare_installer_files():
        return False
    
    # Créer l'installateur
    if not create_installer():
        return False
    
    print("\n" + "=" * 60)
    print("🎉 INSTALLATEUR WINDOWS CRÉÉ AVEC SUCCÈS!")
    print("=" * 60)
    print("📁 Fichier d'installation: dist/TTDProcess-Setup.exe")
    print("\n✨ L'installateur contient:")
    print("   • Interface graphique avec boutons 'Suivant', 'Précédent', 'Annuler'")
    print("   • Pages: Bienvenue, Licence, Dossier d'installation, Progression, Terminé")
    print("   • Raccourcis dans le menu Démarrer et sur le bureau")
    print("   • Désinstalleur intégré")
    print("   • Enregistrement dans 'Ajout/Suppression de programmes'")
    print("\n🎯 Vous pouvez maintenant distribuer TTDProcess-Setup.exe")
    print("\n⚠️  Note: Si vous avez utilisé un exécutable de test, remplacez-le par le vrai exécutable")
    print("   avant de distribuer l'installateur.")
    
    return True

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
