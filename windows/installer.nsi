; GöyAlma TTS — Windows installer (NSIS 3, Unicode, per-user; only the Microsoft VC++ runtime asks for admin)
Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 64

!define APPNAME "GöyAlma TTS"
!define APPKEY "GoyAlmaTTS"
!define PUBLISHER "GöyAlma"
!define WEBSITE "https://www.itsgoyalma.com"
; VERSION, STAGE, OUTFILE, LANGDIR come from the build script (-D)

Name "${APPNAME}"
Caption "${APPNAME} ${VERSION}"
BrandingText "GöyAlma · itsgoyalma.com"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\GoyAlma TTS"
InstallDirRegKey HKCU "Software\${APPKEY}" "InstallDir"
RequestExecutionLevel user
ShowInstDetails hide
ShowUninstDetails hide

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1068 "ProductName" "${APPNAME}"
VIAddVersionKey /LANG=1068 "CompanyName" "${PUBLISHER}"
VIAddVersionKey /LANG=1068 "FileDescription" "${APPNAME} quraşdırması"
VIAddVersionKey /LANG=1068 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=1068 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1068 "LegalCopyright" "© 2026 GöyAlma"

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

!define MUI_ICON "${STAGE}\goyalma-tts.ico"
!define MUI_UNICON "${STAGE}\goyalma-tts.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${STAGE}\nsis-welcome.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "${STAGE}\nsis-welcome.bmp"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "${STAGE}\nsis-header.bmp"
!define MUI_HEADERIMAGE_UNBITMAP "${STAGE}\nsis-header.bmp"
!define MUI_ABORTWARNING
!define MUI_UNABORTWARNING

; An update installs over the previous version: program files are replaced, while the downloaded model,
; libraries, voices, settings and the measured speed in %LOCALAPPDATA%\GoyAlma TTS are kept (nothing is downloaded again).
Var OldVersion
Var WelcomeTitle
Var WelcomeText
Var FinishText
!define MUI_WELCOMEPAGE_TITLE "$WelcomeTitle"
!define MUI_WELCOMEPAGE_TEXT "$WelcomeText"
!insertmacro MUI_PAGE_WELCOME
!define MUI_LICENSEPAGE_BUTTON "&İrəli >"
!define MUI_LICENSEPAGE_TEXT_BOTTOM "Davam etmək üçün «İrəli» düyməsini sıxın."
!insertmacro MUI_PAGE_LICENSE "${STAGE}\notice.txt"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "GöyAlma TTS quraşdırıldı"
!define MUI_FINISHPAGE_TEXT "$FinishText"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "GöyAlma TTS-i indi aç"
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchApp
!define MUI_FINISHPAGE_LINK "www.itsgoyalma.com"
!define MUI_FINISHPAGE_LINK_LOCATION "${WEBSITE}"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGEEX "${LANGDIR}" "Azerbaijani"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "GöyAlma TTS 64-bit Windows (x64) tələb edir."
    Abort
  ${EndIf}
  ReadRegStr $OldVersion HKCU "Software\${APPKEY}" "Version"
  ${If} $OldVersion != ""
  ${AndIf} ${FileExists} "$INSTDIR\app\launch.pyw"
    StrCpy $WelcomeTitle "GöyAlma TTS yenilənir"
    StrCpy $WelcomeText "Kompüterinizdə GöyAlma TTS $OldVersion var. Bu quraşdırma onu ${VERSION} versiyasına yeniləyəcək.$\r$\n$\r$\nYüklənmiş səs modeli, kitabxanalar, səsləriniz, parametrləriniz və yaratdığınız səs faylları saxlanılır — heç nə yenidən yüklənməyəcək və köhnə versiyanı silməyə ehtiyac yoxdur.$\r$\n$\r$\n$_CLICK"
    StrCpy $FinishText "GöyAlma TTS ${VERSION} versiyasına yeniləndi.$\r$\n$\r$\nYeni versiyada proqram ilk açılışda kompüterinizin sürətini bir dəfə ölçür, GöyAlma salamlamasını səsləndirir və sizin üçün ən uyğun rejimi seçir."
  ${Else}
    StrCpy $WelcomeTitle "GöyAlma TTS-ə xoş gəlmisiniz"
    StrCpy $WelcomeText "Mətni öz kompüterinizdə, internetsiz, təbii Azərbaycan səsi ilə səsləndirin.$\r$\n$\r$\nQuraşdırma bir neçə saniyə çəkir. Proqramı ilk dəfə açanda o, səs modelini və lazım olan kitabxanaları (təxminən 4–7 GB) özü yükləyəcək — bunun üçün bir dəfə internet lazımdır.$\r$\n$\r$\n$_CLICK"
    StrCpy $FinishText "Proqram «Start» menyusunda və iş masasında «GöyAlma TTS» adı ilə yerləşir.$\r$\n$\r$\nİlk açılışda səs modeli avtomatik yüklənəcək. Bağlantınız kəsilsə, növbəti açılışda qaldığı yerdən davam edəcək. Sonda proqram kompüterinizin sürətini ölçür, GöyAlma salamlamasını səsləndirir və sizin üçün ən uyğun rejimi seçir."
  ${EndIf}
FunctionEnd

; PyTorch needs the Microsoft Visual C++ 2015-2022 x64 runtime (MSVCP140.dll); fresh Windows does not have it.
; Sets $0 to 1 when it must be installed.
Function NeedVCRedist
  StrCpy $0 0
  ${DisableX64FSRedirection}
  IfFileExists "$WINDIR\System32\msvcp140.dll" 0 missing
  IfFileExists "$WINDIR\System32\vcruntime140_1.dll" 0 missing
  ${EnableX64FSRedirection}
  SetRegView 64
  ReadRegDWORD $1 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Installed"
  ReadRegDWORD $2 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Minor"
  SetRegView lastused
  ${If} $1 <> 1
  ${OrIf} $2 < 40
    StrCpy $0 1
  ${EndIf}
  Return
  missing:
  ${EnableX64FSRedirection}
  StrCpy $0 1
FunctionEnd

Function InstallVCRedist
  Call NeedVCRedist
  ${If} $0 == 1
    DetailPrint "Microsoft Visual C++ Runtime quraşdırılır…"
    ExecWait '"$INSTDIR\redist\vc_redist.x64.exe" /install /passive /norestart' $3
    DetailPrint "Microsoft Visual C++ Runtime: kod $3"
    Call NeedVCRedist
    ${If} $0 == 1
    ${AndIf} $3 <> 3010
    ${AndIf} $3 <> 1641
      MessageBox MB_ICONEXCLAMATION|MB_OK "Microsoft Visual C++ Runtime quraşdırılmadı (kod $3).$\r$\n$\r$\nSəs mühərriki onsuz işləmir. Proqram ilk açılışda onu yenidən quraşdırmağa cəhd edəcək — açılan Windows pəncərəsində icazə verin."
    ${EndIf}
  ${EndIf}
FunctionEnd

Function LaunchApp
  Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\app\launch.pyw"'
FunctionEnd

Function CloseRunning
  IfFileExists "$INSTDIR\python\pythonw.exe" 0 done
    nsExec::Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\app\launch.pyw" --quit'
    Pop $0
    Sleep 1500
  done:
FunctionEnd

Function un.CloseRunning
  IfFileExists "$INSTDIR\python\pythonw.exe" 0 done
    nsExec::Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\app\launch.pyw" --quit'
    Pop $0
    Sleep 1500
  done:
FunctionEnd

Section "GöyAlma TTS" SecMain
  SectionIn RO
  Call CloseRunning
  ; replace program files on update; downloaded model and voices live in %LOCALAPPDATA%\GoyAlma TTS
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  SetOutPath "$INSTDIR"
  File "${STAGE}\goyalma-tts.ico"
  SetOutPath "$INSTDIR\python"
  File /r "${STAGE}\python\*.*"
  SetOutPath "$INSTDIR\app"
  File /r "${STAGE}\app\*.*"
  SetOutPath "$INSTDIR\redist"
  File "${STAGE}\redist\vc_redist.x64.exe"
  SetOutPath "$INSTDIR"
  Call InstallVCRedist

  WriteUninstaller "$INSTDIR\Uninstall GoyAlma TTS.exe"
  CreateShortCut "$SMPROGRAMS\GöyAlma TTS.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\launch.pyw"' "$INSTDIR\goyalma-tts.ico" 0 SW_SHOWNORMAL "" "Azərbaycan dilində lokal səsləndirmə"
  CreateShortCut "$DESKTOP\GöyAlma TTS.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\launch.pyw"' "$INSTDIR\goyalma-tts.ico" 0 SW_SHOWNORMAL "" "Azərbaycan dilində lokal səsləndirmə"

  WriteRegStr HKCU "Software\${APPKEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\${APPKEY}" "Version" "${VERSION}"
  !define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPKEY}"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\goyalma-tts.ico"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNKEY}" "URLInfoAbout" "${WEBSITE}"
  WriteRegStr HKCU "${UNKEY}" "HelpLink" "${WEBSITE}"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall GoyAlma TTS.exe"'
  WriteRegStr HKCU "${UNKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall GoyAlma TTS.exe" /S'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  Call un.CloseRunning
  Delete "$SMPROGRAMS\GöyAlma TTS.lnk"
  Delete "$DESKTOP\GöyAlma TTS.lnk"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\redist"
  Delete "$INSTDIR\goyalma-tts.ico"
  Delete "$INSTDIR\Uninstall GoyAlma TTS.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPKEY}"
  DeleteRegKey HKCU "Software\${APPKEY}"
  IfSilent keep
  MessageBox MB_YESNO|MB_ICONQUESTION "Yüklənmiş səs modeli və kitabxanalar da silinsin? (təxminən 4–7 GB)$\r$\n$\r$\nYaratdığınız səs faylları «Sənədlər\GoyAlma TTS» qovluğunda qalır." IDNO keep
    RMDir /r "$LOCALAPPDATA\GoyAlma TTS"
  keep:
SectionEnd
