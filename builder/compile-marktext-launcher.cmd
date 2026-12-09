@echo off
setlocal
cd /d "%GITHUB_WORKSPACE%"
for /f "usebackq delims=" %%I in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%I"
if not defined VS exit /b 1
call "%VS%\VC\Auxiliary\Build\vcvars64.bat"
if errorlevel 1 exit /b 1
>build-report\marktext-launcher.rc echo 1 ICON "stage\\MarkTextPortable\\App\\AppInfo\\appicon.ico"
rc /nologo /fo build-report\marktext-launcher.res build-report\marktext-launcher.rc
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /MT /DUNICODE /D_UNICODE /Fo:build-report\MarkTextPortable.obj builder\MarkTextPortable.cpp build-report\marktext-launcher.res /link /SUBSYSTEM:WINDOWS /OUT:stage\MarkTextPortable\MarkTextPortable.exe shell32.lib user32.lib
exit /b %errorlevel%
