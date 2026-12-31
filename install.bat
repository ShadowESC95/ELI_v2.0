@echo off
REM ELI v2.0 - Windows installer (delegates to the full-featured PowerShell installer)
REM   install.bat            -> install from the frozen lock, with the engine for this computer, and set the database up
REM   install.bat /cpu       -> the same without the graphics card
REM   install.bat /latest    -> version ranges instead of the frozen lock
setlocal
set SCRIPT_DIR=%~dp0
set PS_ARGS=

:parse
if "%~1"=="" goto run
if /I "%~1"=="/cpu"           set PS_ARGS=%PS_ARGS% -CpuOnly
if /I "%~1"=="--cpu-only"     set PS_ARGS=%PS_ARGS% -CpuOnly
if /I "%~1"=="/cuda"          set PS_ARGS=%PS_ARGS% -InstallCuda
if /I "%~1"=="--install-cuda" set PS_ARGS=%PS_ARGS% -InstallCuda
if /I "%~1"=="/latest"        set PS_ARGS=%PS_ARGS% -Latest
shift
goto parse

:run
where powershell >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Windows PowerShell is required to install ELI v2.0.
    pause
    exit /b 1
)
echo [..] Launching the ELI v2.0 PowerShell installer...
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%install.ps1"%PS_ARGS%
set RC=%ERRORLEVEL%
if not "%ELI_INSTALLER_UNATTENDED%"=="1" pause
exit /b %RC%
