; ═══════════════════════════════════════════════════════════════
;  PC-CONTROLR — مُثبّت ويندوز (يُبنى في GitHub Actions بـ ISCC)
;  بلا شاشة اختيار المجلد (تثبيت ثابت بنفس المجلد دائماً) + اختصار سطح المكتب + تشغيل تلقائي
;  الإصدار يُحقن من updater.APP_VERSION عبر sed في سير العمل
; ═══════════════════════════════════════════════════════════════
[Setup]
AppId={{9C4B7E2A-5D18-4F3E-B6A9-71E2D0C8F4B5}
AppName=PC-CONTROLR
AppVersion=@VERSION@
AppPublisher=PC-CONTROLR
DefaultDirName={autopf}\PC-CONTROLR
DisableProgramGroupPage=yes
DisableDirPage=yes
OutputBaseFilename=PC-CONTROLR-Setup
OutputDir=installer-out
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\PC-CONTROLR.exe
UninstallDisplayName=PC-CONTROLR
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; \
    GroupDescription: "Additional icons:"
Name: "autostart"; Description: "Start &automatically when Windows starts"; \
    GroupDescription: "Startup:"

[Files]
Source: "dist\PC-CONTROLR\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autodesktop}\PC-CONTROLR"; Filename: "{app}\PC-CONTROLR.exe"; \
    Tasks: desktopicon
Name: "{autoprograms}\PC-CONTROLR"; Filename: "{app}\PC-CONTROLR.exe"

[Registry]
; تشغيل تلقائي مع بدء النظام (يبدأ صامتاً في الخردل)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; \
    ValueType: string; ValueName: "PC-CONTROLR"; \
    ValueData: """{app}\PC-CONTROLR.exe"" --startup"; \
    Flags: uninsdeletevalue; Tasks: autostart

; عند إلغاء التثبيت: إيقاف التطبيق والحارس قبل حذف الملفات
[UninstallRun]
Filename: "{app}\PC-CONTROLR.exe"; Parameters: "--uninstall"; \
    RunOnceId: "StopPCCTRL"; Flags: runhidden waituntilterminated

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
