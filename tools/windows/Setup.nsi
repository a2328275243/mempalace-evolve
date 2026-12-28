Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID zlib
SetDatablockOptimize off
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!define PRODUCT "MemPalace Evolve"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MemPalaceEvolve"
Name "MemPalace Evolve ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\MemPalace Evolve"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "MemPalace Evolve"
VIAddVersionKey "FileDescription" "MemPalace Evolve Windows x64 Setup"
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
    MessageBox MB_OK|MB_ICONSTOP "MemPalace Evolve requires 64-bit Windows."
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
  ; Retire only known distribution metadata. Keep user files and data.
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
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\MemPalace Evolve"
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\MemPalace Evolve\MemPalace Evolve.lnk" "$INSTDIR\MemPalace.exe"
  CreateShortcut "$SMPROGRAMS\MemPalace Evolve\MemPalace CLI.lnk" "$INSTDIR\MemPalace-CLI.exe"
  CreateShortcut "$SMPROGRAMS\MemPalace Evolve\Quick Start.lnk" "$INSTDIR\QuickStart.txt"
  CreateShortcut "$DESKTOP\MemPalace Evolve.lnk" "$INSTDIR\MemPalace.exe"
  WriteRegStr HKCU "${REGKEY}" "DisplayName" "MemPalace Evolve"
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
  Delete "$DESKTOP\MemPalace Evolve.lnk"
  Delete "$SMPROGRAMS\MemPalace Evolve\MemPalace Evolve.lnk"
  Delete "$SMPROGRAMS\MemPalace Evolve\MemPalace CLI.lnk"
  Delete "$SMPROGRAMS\MemPalace Evolve\Quick Start.lnk"
  RMDir "$SMPROGRAMS\MemPalace Evolve"
  !include "${REMOVE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${REGKEY}"
SectionEnd
