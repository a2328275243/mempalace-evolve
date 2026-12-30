Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 8
SetDatablockOptimize off
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!ifdef LITE
  !define PRODUCT "MemPalace Evolve Lite"
  !define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MemPalaceEvolveLite"
!else
  !define PRODUCT "MemPalace Evolve"
  !define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MemPalaceEvolve"
!endif
Name "${PRODUCT} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${PRODUCT}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "FileDescription" "${PRODUCT} Windows x64 Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Copyright 2026 DreamSeed"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\MemPalace.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "${PRODUCT} requires 64-bit Windows."
    Abort
  ${EndIf}
FunctionEnd

Section "MemPalace"
  SetShellVarContext current
  SetOverwrite on
  !include "${FILES}"
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PORTABLE" $1
  IfErrors install
    Goto done
  install:
  ; Both editions shipped in 0.5.2. Only remove that version's known metadata.
  !define V052INFO "$INSTDIR\runtime\Lib\site-packages\mempalace_evolve-0.5.2.dist-info"
  Delete "${V052INFO}\entry_points.txt"
  Delete "${V052INFO}\METADATA"
  Delete "${V052INFO}\RECORD"
  Delete "${V052INFO}\WHEEL"
  Delete "${V052INFO}\licenses\LICENSE"
  RMDir "${V052INFO}\licenses"
  RMDir "${V052INFO}"
  !undef V052INFO
  ; Both editions shipped in 0.5.1. Only remove that version's known metadata.
  !define V051INFO "$INSTDIR\runtime\Lib\site-packages\mempalace_evolve-0.5.1.dist-info"
  Delete "${V051INFO}\entry_points.txt"
  Delete "${V051INFO}\METADATA"
  Delete "${V051INFO}\RECORD"
  Delete "${V051INFO}\WHEEL"
  Delete "${V051INFO}\licenses\LICENSE"
  RMDir "${V051INFO}\licenses"
  RMDir "${V051INFO}"
  !undef V051INFO
!ifndef LITE
  ; Retire only known distribution metadata. Keep user files and data.
  !define V050INFO "$INSTDIR\runtime\Lib\site-packages\mempalace_evolve-0.5.0.dist-info"
  Delete "${V050INFO}\entry_points.txt"
  Delete "${V050INFO}\METADATA"
  Delete "${V050INFO}\RECORD"
  Delete "${V050INFO}\WHEEL"
  Delete "${V050INFO}\licenses\LICENSE"
  RMDir "${V050INFO}\licenses"
  RMDir "${V050INFO}"
  !undef V050INFO
  !define PREVINFO "$INSTDIR\runtime\Lib\site-packages\mempalace_evolve-0.4.0.dist-info"
  Delete "${PREVINFO}\entry_points.txt"
  Delete "${PREVINFO}\METADATA"
  Delete "${PREVINFO}\RECORD"
  Delete "${PREVINFO}\WHEEL"
  Delete "${PREVINFO}\licenses\LICENSE"
  RMDir "${PREVINFO}\licenses"
  RMDir "${PREVINFO}"
  !undef PREVINFO
  !define LASTINFO "$INSTDIR\runtime\Lib\site-packages\mempalace_evolve-0.3.0.dist-info"
  Delete "${LASTINFO}\entry_points.txt"
  Delete "${LASTINFO}\METADATA"
  Delete "${LASTINFO}\RECORD"
  Delete "${LASTINFO}\WHEEL"
  Delete "${LASTINFO}\licenses\LICENSE"
  RMDir "${LASTINFO}\licenses"
  RMDir "${LASTINFO}"
  !undef LASTINFO
  !define OLDINFO "$INSTDIR\runtime\Lib\site-packages\mempalace_evolve-0.2.0.dist-info"
  Delete "${OLDINFO}\entry_points.txt"
  Delete "${OLDINFO}\METADATA"
  Delete "${OLDINFO}\RECORD"
  Delete "${OLDINFO}\WHEEL"
  Delete "${OLDINFO}\licenses\LICENSE"
  RMDir "${OLDINFO}\licenses"
  RMDir "${OLDINFO}"
  !undef OLDINFO
!endif
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\${PRODUCT}"
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\${PRODUCT}\${PRODUCT}.lnk" "$INSTDIR\MemPalace.exe"
  CreateShortcut "$SMPROGRAMS\${PRODUCT}\MemPalace CLI.lnk" "$INSTDIR\MemPalace-CLI.exe"
  CreateShortcut "$SMPROGRAMS\${PRODUCT}\Quick Start.lnk" "$INSTDIR\QuickStart.txt"
  CreateShortcut "$DESKTOP\${PRODUCT}.lnk" "$INSTDIR\MemPalace.exe"
  WriteRegStr HKCU "${REGKEY}" "DisplayName" "${PRODUCT}"
  WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${REGKEY}" "Publisher" "DreamSeed"
  WriteRegStr HKCU "${REGKEY}" "DisplayIcon" "$INSTDIR\MemPalace.exe"
  WriteRegStr HKCU "${REGKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
  done:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$DESKTOP\${PRODUCT}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT}\${PRODUCT}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT}\MemPalace CLI.lnk"
  Delete "$SMPROGRAMS\${PRODUCT}\Quick Start.lnk"
  RMDir "$SMPROGRAMS\${PRODUCT}"
  !include "${REMOVE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${REGKEY}"
SectionEnd
