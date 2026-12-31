# ELI v2.0 -- Windows PowerShell installer
# Run: powershell -ExecutionPolicy Bypass -File install.ps1 [-CpuOnly] [-Latest] [-CudaVersion cu126]

param(
    [switch]$CpuOnly,
    [switch]$Gpu,           # as without it: an install is for the card here, whatever its maker
    [switch]$Latest,        # use requirements.txt ranges instead of the frozen lock
    [switch]$InstallCuda,   # as without it: nothing has to be there first
    [switch]$Yes,           # non-interactive: accept the plan + use detected defaults
    [switch]$AutoModel,     # download a model (sized to VRAM) after install
    [switch]$NoModel,       # never download a model
    [string]$Model = "",    # download a specific model key after install
    [string]$CudaVersion = ""   # a PyTorch build to take instead of the newest that runs on the card
)

$ErrorActionPreference = "Stop"

function Eli-Progress {
    param([string]$Phase, [int]$Pct, [string]$Msg)
    Write-Host "[ELI-PROGRESS] phase=$Phase pct=$Pct msg=$Msg"
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
# Invoke-Native: every check of a program, and every program whose output is hidden, goes through
# it. Under "Stop", Windows PowerShell 5.1 ends the script on the first line a program writes to a
# redirected stderr; the helper relaxes that for its own call only.
. (Join-Path $ScriptDir "scripts\eli_native.ps1")
$Venv = Join-Path $ScriptDir ".venv"
$env:ELI_PROJECT_ROOT = $ScriptDir
if (-not $env:ELI_DATA_DIR) { $env:ELI_DATA_DIR = Join-Path $ScriptDir "artifacts" }
if (-not $env:ELI_CONFIG_DIR) { $env:ELI_CONFIG_DIR = Join-Path $ScriptDir "config" }
if (-not $env:ELI_MODELS_DIR) { $env:ELI_MODELS_DIR = Join-Path $ScriptDir "models" }
if (-not $env:ELI_CACHE_DIR) { $env:ELI_CACHE_DIR = Join-Path $ScriptDir "cache" }
if ($env:PYTHONPATH) { $env:PYTHONPATH = "$ScriptDir;$env:PYTHONPATH" } else { $env:PYTHONPATH = $ScriptDir }
# Frozen lock by default (reproducible); -Latest uses the Windows/range profile.
$RequirementCandidates = if ($Latest) {
    @( (Join-Path $ScriptDir "requirements-windows.txt"), (Join-Path $ScriptDir "requirements.txt") )
} else {
    @( (Join-Path $ScriptDir "requirements.lock.txt"),
       (Join-Path $ScriptDir "requirements-windows.txt"),
       (Join-Path $ScriptDir "requirements.txt") )
}
$RequirementsFile = $RequirementCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

$WheelhouseCandidates = @(
    (Join-Path $ScriptDir "wheelhouse"),
    (Join-Path $ScriptDir "dist\wheelhouse")
)
$Wheelhouse = $WheelhouseCandidates |
    Where-Object { (Test-Path $_) -and (Get-ChildItem $_ -Filter "*.whl" -ErrorAction SilentlyContinue | Select-Object -First 1) } |
    Select-Object -First 1
$PipFindLinksArgs = @("--prefer-binary")
if ($Wheelhouse) {
    $PipFindLinksArgs = @("--find-links", $Wheelhouse, "--prefer-binary")
}

Write-Host ""
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  ELI v2.0 - Installer (Windows)" -ForegroundColor Cyan
Write-Host "  100% local - private - offline-by-default" -ForegroundColor DarkGray
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host ""

# Check Python: the installed one the most of ELI's packages come ready-made for (scripts\eli_env.py
# pick). Its stderr isn't redirected: Windows PowerShell turns redirected stderr into errors.
$Python = "python"
$BootPython = $null
if (Get-Command python -ErrorAction SilentlyContinue) { $BootPython = "python" }
elseif (Get-Command py -ErrorAction SilentlyContinue) { $BootPython = "py" }
$EnvHelper = Join-Path $ScriptDir "scripts\eli_env.py"
if ($BootPython -and (Test-Path $EnvHelper)) {
    try {
        $Picked = & $BootPython $EnvHelper pick
        if ($LASTEXITCODE -eq 0 -and $Picked) { $Python = ("$Picked").Trim() }
    } catch { $Python = "python" }
}
# The floor is what pyproject.toml declares (eli_env.py versions, oldest first).
$Floor = $null
try {
    $pyVer = & $Python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"
    $Floor = @(& $Python $EnvHelper versions)[0]
    if (-not $Floor -or [Version]$pyVer -lt [Version]$Floor) {
        throw "Python $Floor or newer required, found $pyVer"
    }
} catch {
    Write-Host "[ERROR] Python $(if ($Floor) { "$Floor or newer" } else { '3' }) not found." -ForegroundColor Red
    Write-Host "        Download from https://python.org/downloads/" -ForegroundColor Yellow
    exit 1
}

# -- System report -- full info before anything runs --
Write-Host "--- Your system ---" -ForegroundColor Magenta
Write-Host "[OK] Python      $pyVer" -ForegroundColor Green
Write-Host "[OK] Platform    Windows ($([System.Environment]::OSVersion.Version))" -ForegroundColor Green
& $Python $EnvHelper hardware | ForEach-Object { Write-Host "[OK] $_" -ForegroundColor Green }

# -- Plan --
Write-Host ""
Write-Host "--- Plan ---" -ForegroundColor Magenta
Write-Host ("  - engine          : " + $(if ($CpuOnly) { "for the processor only" } else { "for the processor and graphics card here" }))
Write-Host ("  - dependencies    : " + $(if ($Latest) { "latest ranges" } else { "frozen lock (reproducible)" }))
Write-Host ("  - a model         : " + $(if ($NoModel) { "skip (add one later)" } else { "offered after install" }))
Write-Host "  - data            : offline-by-default, fresh local databases"
if (-not $Yes) {
    $ans = Read-Host "  Proceed? [Y/n]"
    if ($ans -match '^[Nn]') { Write-Host "Aborted - nothing changed."; exit 0 }
    if ((-not $NoModel) -and (-not $AutoModel) -and (-not $Model)) {
        $m = Read-Host "  Choose model(s) to download now? [Y/n]"
        # --choose opens a multi-select menu (pick any number, or auto/all/none). Declining
        # skips only the chat model, as in install.sh: the small embedder memory and recall
        # need is still fetched below. -NoModel stays the one way to skip both.
        $ChooseModel = -not ($m -match '^[Nn]')
    }
}

# Create venv. One whose Python has been removed or replaced exists but cannot start: mend it
# in place when an interpreter of its version is still installed, else rebuild it.
$VenvOk = $false
if (Test-Path "$Venv\Scripts\activate.ps1") {
    try {
        & $Python $EnvHelper status $ScriptDir | Out-Null
        if ($LASTEXITCODE -ne 0) { & $Python $EnvHelper repair $ScriptDir | Out-Null }
        $VenvOk = ($LASTEXITCODE -eq 0)
    } catch { $VenvOk = $true }
    if (-not $VenvOk) {
        Write-Host "[..] Existing .venv no longer matches this system - rebuilding..." -ForegroundColor Yellow
        Remove-Item -Recurse -Force $Venv
    }
}
if ($VenvOk) {
    Write-Host "[OK] Virtual environment already exists." -ForegroundColor Green
} else {
    Write-Host "[..] Creating virtual environment..."
    & $Python -m venv $Venv
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create virtual environment at $Venv"
    }
}

# pip is always run as "python -m pip". pip.exe cannot replace itself: "Upgrading pip" ended
# the installer on every Windows Python that came with a pip older than the newest.
$PythonVenv = "$Venv\Scripts\python.exe"

function Invoke-Pip {
    param([string[]]$Arguments)

    & $PythonVenv -m pip @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "pip failed: $($Arguments -join ' ')"
    }
}

# Whether a Python check in the venv passes, by its exit code; what it prints is not shown.
function Test-VenvPython {
    param([string]$Code)
    return ((Invoke-Native $PythonVenv @("-c", $Code)).ExitCode -eq 0)
}

if (-not $RequirementsFile) {
    throw "Could not find requirements-windows.txt or requirements.txt in $ScriptDir"
}
Write-Host "[OK] Requirements: $RequirementsFile" -ForegroundColor Green
if ($Wheelhouse) {
    Write-Host "[OK] Using bundled wheelhouse: $Wheelhouse" -ForegroundColor Green
}

Write-Host "[..] Upgrading pip..."
Invoke-Pip @("install", "--quiet", "--upgrade", "pip", "wheel")
Invoke-Pip @("install", "--quiet", "setuptools>=68,<82")

# PyTorch, for the wake word, speech, natural voices and pictures. The language model does not use it.
Eli-Progress -Phase torch -Pct 20 -Msg "Installing PyTorch"
$TorchBuild = @(@($(if ($CpuOnly) { "cpu" } else { $CudaVersion })) | Where-Object { $_ })
& $PythonVenv $EnvHelper torch $ScriptDir @TorchBuild @PipFindLinksArgs
if ($LASTEXITCODE -ne 0) { Write-Host "[WARN] Continuing without PyTorch." -ForegroundColor Yellow }

# The inference engine (scripts\eli_env.py llama): ELI's own build for this system, or its source compiled here.
Eli-Progress -Phase llama -Pct 35 -Msg "Installing the inference engine"
$LlamaOptions = @(@("--quiet", $(if ($CpuOnly) { "--cpu-only" })) | Where-Object { $_ })
& $Python $EnvHelper llama $ScriptDir @LlamaOptions
$LlamaInstalled = ($LASTEXITCODE -eq 0)

# ELI v2.0 wheel
Eli-Progress -Phase eli -Pct 55 -Msg "Installing ELI core"
Write-Host "[..] Installing ELI v2.0..."
$Wheel = Get-ChildItem (Join-Path $ScriptDir "dist") -Filter "eli_v2_0-*.whl" -ErrorAction SilentlyContinue | Select-Object -First 1
# [full] includes the llm extra, which asks for exactly ELI's llama-cpp-python: with that build not
# installed above, pip would look for it on PyPI, find no such version and install nothing of the
# set. Then the rest of [full] is installed (eli_env.py extras, as install.sh does).
$EliExtras = "full"
if (-not $LlamaInstalled) {
    $Rest = & $Python $EnvHelper extras $ScriptDir --without llm
    if ($LASTEXITCODE -eq 0 -and $Rest) { $EliExtras = "$Rest".Trim() }
}
$EliTarget = if ($Wheel) { @("$($Wheel.FullName)[$EliExtras]") } else { @("-e", ".[$EliExtras]") }
# The lock bounds this install too. Without it pip took the newest of everything here and the
# lock replaced it below: the newest Qt's add-on packages stayed behind, built for a Qt no
# longer installed. Where the lock cannot be met on this Python, as before.
$Locked = @()
if ((Split-Path $RequirementsFile -Leaf) -eq "requirements.lock.txt") { $Locked = @("-c", $RequirementsFile) }
Push-Location $ScriptDir
try {
    $EliInstalled = $false
    if ($Locked.Count -gt 0) {
        & $PythonVenv -m pip install @PipFindLinksArgs @EliTarget @Locked --quiet
        $EliInstalled = ($LASTEXITCODE -eq 0)
    }
    if (-not $EliInstalled) { Invoke-Pip (@("install") + $PipFindLinksArgs + $EliTarget + @("--quiet")) }
} finally {
    Pop-Location
}

# Remaining deps. The lock pins versions captured on one Python. Where a pin has no build for
# this one, pip installs none of the set, and that used to end the installer here. As in
# install.sh: the version ranges as a set, then one requirement at a time.
Write-Host "[..] Installing dependencies from $(Split-Path $RequirementsFile -Leaf)..."
& $PythonVenv -m pip install @PipFindLinksArgs -r $RequirementsFile --quiet
if ($LASTEXITCODE -ne 0) {
    $Ranges = Join-Path $ScriptDir "requirements-windows.txt"
    if (-not (Test-Path $Ranges)) { $Ranges = $RequirementsFile }
    Write-Host "[WARN] The dependency set did not install as a whole on Python $pyVer." -ForegroundColor Yellow
    $AsASet = $false
    if ($Ranges -ne $RequirementsFile) {
        Write-Host "[WARN] Retrying with version ranges ($(Split-Path $Ranges -Leaf))." -ForegroundColor Yellow
        & $PythonVenv -m pip install @PipFindLinksArgs -r $Ranges --quiet
        $AsASet = ($LASTEXITCODE -eq 0)
    }
    if (-not $AsASet) {
        Write-Host "[WARN] Installing the requirements one at a time; this takes a few minutes longer." -ForegroundColor Yellow
        & $Python $EnvHelper install-each $ScriptDir $Ranges @PipFindLinksArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[WARN] Some packages could not be installed (named above). ELI runs without them; what uses them is unavailable." -ForegroundColor Yellow
        }
    }
}

# Verify core + GUI imports in the project venv (GUI wheels belong in .venv only).
Write-Host "[..] Verifying installation..."
if (-not (Test-VenvPython "import eli")) {
    throw "'import eli' failed in the virtual environment - the package did not install."
}
$QtWorks = "from eli.gui.qt_compat import real_qt_available; import sys; sys.exit(0 if real_qt_available() else 1)"
if (-not (Test-VenvPython $QtWorks)) {
    Write-Host "[WARN] GUI bindings not importable - installing portable bootstrap into .venv..." -ForegroundColor Yellow
    $Bootstrap = Join-Path $ScriptDir "requirements-portable-bootstrap.txt"
    if (Test-Path $Bootstrap) {
        Invoke-Pip (@("install") + $PipFindLinksArgs + @("-r", $Bootstrap))
    } else {
        Invoke-Pip (@("install") + $PipFindLinksArgs + @("PySide6>=6.6.0"))
    }
    if (Test-VenvPython $QtWorks) {
        Write-Host "[OK] GUI bindings (PySide6) installed in .venv." -ForegroundColor Green
    } else {
        Write-Host "[WARN] PySide6 still not importable - re-run install.ps1 -Yes or use wheelhouse/ offline wheels." -ForegroundColor Yellow
    }
}

# Seed a clean offline config (never overwrite) + init data dirs/databases.
$Settings = Join-Path $ScriptDir "config\settings.json"
$Template = Join-Path $ScriptDir "config\templates\settings.template.json"
if ((-not (Test-Path $Settings)) -and (Test-Path $Template)) {
    New-Item -ItemType Directory -Force -Path (Join-Path $ScriptDir "config") | Out-Null
    Copy-Item $Template $Settings
    Write-Host "[OK] Seeded clean config: config\settings.json" -ForegroundColor Green
}
New-Item -ItemType Directory -Force -Path (Join-Path $ScriptDir "models") | Out-Null
$TemplateDbDir = Join-Path $ScriptDir "config\templates\db"
$ArtifactDbDir = Join-Path $ScriptDir "artifacts\db"
if (Test-Path $TemplateDbDir) {
    New-Item -ItemType Directory -Force -Path $ArtifactDbDir | Out-Null
    $Existing = Get-ChildItem -Path $ArtifactDbDir -Filter "*.sqlite3" -ErrorAction SilentlyContinue
    if (-not $Existing) {
        Copy-Item (Join-Path $TemplateDbDir "*.sqlite3") $ArtifactDbDir -ErrorAction SilentlyContinue
        if (Get-ChildItem -Path $ArtifactDbDir -Filter "*.sqlite3" -ErrorAction SilentlyContinue) {
            Write-Host "[OK] Seeded blank database templates from config\templates\db\" -ForegroundColor Green
        }
    }
}
Write-Host "[..] Initialising data directories and full database architecture..."
# Build EVERY store + table up front (blank slate -- schema only, no personal data).
& $PythonVenv -m eli.core.init_data
if ($LASTEXITCODE -eq 0) { Write-Host "[OK] Full database architecture ready (blank slate)." -ForegroundColor Green }
else { Write-Host "[WARN] Some stores deferred to first launch (self-build on first use)." -ForegroundColor Yellow }

Write-Host "[..] Ensuring capability manifest and command reference..."
# Native (python) non-zero exits do NOT throw in PowerShell, so a try/catch can't see
# them -- check $LASTEXITCODE explicitly (same pattern Invoke-Pip uses).
# No double quote inside the code: PowerShell has no backslash escape, so \" ended the string
# and Python was handed half a line (this step failed on every Windows install).
& $PythonVenv -c "from eli.tools.registry.capability_updater import update_capability_manifest; r=update_capability_manifest(); assert r.get('ok'), r; print('[OK]', r.get('total', 0), 'capabilities indexed')"
if ($LASTEXITCODE -ne 0) {
    if (Test-Path (Join-Path $ScriptDir "capability_manifest.json")) {
        Write-Host "[OK] Using shipped capability_manifest.json (regeneration skipped)." -ForegroundColor Green
    } else {
        Write-Host "[WARN] Capability manifest missing -- run: .venv\Scripts\python -m eli.tools.registry.capability_updater" -ForegroundColor Yellow
    }
}

# -- Optional system tools (best-effort via winget): ffmpeg = media/whisper, tesseract = OCR --
# Non-fatal. Windows uses native APIs for volume/clipboard/notifications, so only these help.
if (Get-Command winget -ErrorAction SilentlyContinue) {
    Write-Host "[..] Installing optional system tools (ffmpeg, tesseract) via winget..."
    foreach ($id in @("Gyan.FFmpeg", "UB-Mannheim.TesseractOCR", "mpv.MPV")) {
        Invoke-Native winget @("install", "--id", $id, "--silent", "--accept-package-agreements", "--accept-source-agreements") -Show | Out-Null
    }
    Write-Host "[OK] Optional system tools step done (skips any already present)." -ForegroundColor Green
} else {
    Write-Host "[..] winget not found -- optional: install FFmpeg + Tesseract OCR for media/OCR features." -ForegroundColor DarkGray
}

# -- Optional model download -- the one online step --
$ModelStatus = "none yet"
$existingModel = Get-ChildItem (Join-Path $ScriptDir "models") -Filter "*.gguf" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($existingModel) {
    $ModelStatus = "already present"
} elseif ((-not $NoModel) -and ($AutoModel -or $Model -or $ChooseModel)) {
    Write-Host "[..] Model download - the one online step..."
    $modelArg = if ($Model) { $Model } elseif ($ChooseModel) { "--choose" } else { "--auto" }
    & $PythonVenv -m eli.core.model_download $modelArg
    if ($LASTEXITCODE -eq 0) { $ModelStatus = "downloaded" } else { $ModelStatus = "download failed (fetch later)" }
}

# Required support model: the text embedder (memory/RAG). Tiny (~85 MB), not optional;
# fetch it whenever online is allowed, even if a chat model was already present/skipped.
if (-not $NoModel) {
    Write-Host "[..] Ensuring the text embedder (required for memory/RAG) is present..."
    & $PythonVenv -m eli.core.model_download --aux
    if ($LASTEXITCODE -eq 0) { Write-Host "[OK] Embedder ready." -ForegroundColor Green }
    else { Write-Host "[WARN] Embedder fetch deferred (run: python -m eli.core.model_download --aux)" -ForegroundColor Yellow }
}

# Voice weights: required for web-server mic -- always fetch, not gated on chat model.
$VoiceStatus = "skipped"
Write-Host "[..] Ensuring voice models (local STT + TTS, for browser/desktop voice) are present..."
& $PythonVenv -m eli.runtime.voice_assets
if ($LASTEXITCODE -eq 0) { Write-Host "[OK] Voice models ready." -ForegroundColor Green; $VoiceStatus = "ready" }
else { Write-Host "[WARN] Voice models deferred (run: .venv\Scripts\python -m eli.runtime.voice_assets)" -ForegroundColor Yellow; $VoiceStatus = "deferred (fetch later)" }

Eli-Progress -Phase finish -Pct 100 -Msg "Installation complete"
Write-Host ""
Write-Host "==================================================" -ForegroundColor Green
Write-Host "  ELI v2.0 - installation complete" -ForegroundColor Green
Write-Host "==================================================" -ForegroundColor Green
Write-Host ""
Write-Host "--- Summary ---" -ForegroundColor Magenta
if ($LlamaInstalled) { Write-Host "[OK] Engine      ready" -ForegroundColor Green }
else { Write-Host "[WARN] Engine    not installed: ELI cannot run a local model until it is (see above)" -ForegroundColor Yellow }
Write-Host "[OK] Model       $ModelStatus" -ForegroundColor Green
Write-Host "[OK] Voice       $VoiceStatus" -ForegroundColor Green
Write-Host "[OK] Data        fresh local databases, offline-by-default" -ForegroundColor Green
Write-Host ""
Write-Host "--- Launch ---" -ForegroundColor Magenta
Write-Host "[..] Installing Start Menu shortcuts with ELI icon..."
powershell -ExecutionPolicy Bypass -File "$ScriptDir\scripts\install_desktop_apps.ps1"
if ($LASTEXITCODE -ne 0) {
    Write-Host "[WARN] Start Menu shortcuts were not added. ELI is installed; add them later with the command below." -ForegroundColor Yellow
}
Write-Host "  .\eli.bat                                  # desktop app (GUI)" -ForegroundColor White
Write-Host "  .\scripts\eli_serve.ps1 -Lan               # web app for phone / tablet" -ForegroundColor White
Write-Host "  powershell -File scripts\install_desktop_apps.ps1   # add Start Menu shortcuts" -ForegroundColor White
Write-Host ""
if (($ModelStatus -eq "none yet") -or ($ModelStatus -like "download failed*")) {
    Write-Host "  No model yet - the first-run wizard offers a download, or run:" -ForegroundColor DarkGray
    Write-Host "    .venv\Scripts\python -m eli.core.model_download --auto" -ForegroundColor White
    Write-Host ""
}
Write-Host "ELI stays offline by default; model downloads are a deliberate one-time action." -ForegroundColor DarkGray
# The installation is complete. Say so to whatever started this script (the graphical
# installer, a build job): without this the result was the last optional step's.
exit 0
