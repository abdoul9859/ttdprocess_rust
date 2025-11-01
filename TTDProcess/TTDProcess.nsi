!include "MUI2.nsh"
!include "FileFunc.nsh"

!define APP_NAME "TTDProcess"
!define APP_VERSION "1.0.0"
!define APP_PUBLISHER "TTDProcess Team"
!define APP_URL "https://github.com/your-repo/TTDProcess"
!define APP_DESCRIPTION "Logiciel d'analyse de flux de sève"

Name "${APP_NAME} ${APP_VERSION}"
OutFile "dist\TTDProcess-Setup.exe"
InstallDir "$ProgramFiles64\${APP_NAME}"
InstallDirRegKey HKLM "Software\${APP_NAME}" "Install_Dir"
RequestExecutionLevel admin
SetCompress auto
SetCompressor /SOLID lzma

; Interface utilisateur moderne
; !define MUI_ICON "icon.ico"
; !define MUI_UNICON "icon.ico"
; !define MUI_HEADERIMAGE
; !define MUI_HEADERIMAGE_BITMAP "header.bmp"
; !define MUI_WELCOMEFINISHPAGE_BITMAP "wizard.bmp"
; !define MUI_UNWELCOMEFINISHPAGE_BITMAP "wizard.bmp"

; Pages d'installation
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "LICENSE.txt"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

; Pages de désinstallation
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

; Langues
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "French"

; Variables
Var StartMenuFolder

Section "Install" SecMain
  SetOutPath "$INSTDIR"
  
  ; Fichiers principaux
  File /r "dist\TTDProcess\*.*"
  
  ; Créer le dossier de données utilisateur
  CreateDirectory "$APPDATA\${APP_NAME}"
  
  ; Sauvegarder le répertoire d'installation
  WriteRegStr HKLM "Software\${APP_NAME}" "Install_Dir" "$INSTDIR"
  
  ; Créer les raccourcis dans le menu Démarrer
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\TTDProcess.exe" "" "$INSTDIR\TTDProcess.exe" 0
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\Guide d'utilisation.lnk" "$INSTDIR\docs\TTDProcess_Guide.docx" "" "$INSTDIR\docs\TTDProcess_Guide.docx" 0
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\Désinstaller ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\Uninstall.exe" 0
  
  ; Raccourci sur le bureau (optionnel)
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\TTDProcess.exe" "" "$INSTDIR\TTDProcess.exe" 0
  
  ; Créer le désinstalleur
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  
  ; Enregistrer dans Ajout/Suppression de programmes
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "UninstallString" "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "DisplayIcon" "$INSTDIR\TTDProcess.exe"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "URLInfoAbout" "${APP_URL}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "HelpLink" "${APP_URL}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "Comments" "${APP_DESCRIPTION}"
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "NoModify" 1
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "NoRepair" 1
  
  ; Calculer la taille d'installation
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  ; Supprimer les raccourcis
  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Guide d'utilisation.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Désinstaller ${APP_NAME}.lnk"
  RMDir "$SMPROGRAMS\${APP_NAME}"

  ; Supprimer les fichiers d'installation
  RMDir /r "$INSTDIR"
  
  ; Supprimer les données utilisateur (avec confirmation)
  MessageBox MB_YESNO "Voulez-vous supprimer les données utilisateur (fichiers de configuration, logs, etc.) ?" IDNO skip_user_data
  RMDir /r "$APPDATA\${APP_NAME}"
  skip_user_data:

  ; Supprimer les clés de registre
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}"
  DeleteRegKey HKLM "Software\${APP_NAME}"
SectionEnd

; Descriptions des sections
LangString DESC_SecMain ${LANG_FRENCH} "Installation des fichiers principaux de ${APP_NAME}"
LangString DESC_SecMain ${LANG_ENGLISH} "Install main ${APP_NAME} files"

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} $(DESC_SecMain)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

