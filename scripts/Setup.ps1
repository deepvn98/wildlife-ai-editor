# Wildlife AI Editor: one-time setup on a new Windows machine (current user only, no admin needed).
# Run it from the folder of the package:   powershell -ExecutionPolicy Bypass -File Setup.ps1
#   -WithSfxEnv    also create the local analysis environment of Auto SFX (about 6 GB, NVIDIA GPU recommended)
#   -SkipFrontend  do not run npm (only when node_modules and dist were copied over by hand)
#   -SkipPanel / -SkipShortcut  do not install the Premiere panel / do not create the desktop shortcut (used to test the package on a machine that already has them)
# Needs internet for: pip, npm and the Electron binary. Nothing of your projects is uploaded.
param([switch]$WithSfxEnv, [switch]$SkipFrontend, [switch]$SkipPanel, [switch]$SkipShortcut)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$app = Join-Path $root "wildlife-ai-editor"
$panel = Join-Path $root "anm-premiere-panel"
if (-not (Test-Path (Join-Path $app "package.json"))) { throw "Run this script from the package folder (wildlife-ai-editor next to Setup.ps1)." }

function Step($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

Step "1/6 Checking the tools this machine needs"
$missing = @()
$pyOk = $false
if (Have "python") { $pyOk = ((& python -c "import sys; print(int(sys.version_info >= (3, 11)))") -eq "1") }
if (-not $pyOk) { $missing += "Python 3.11 or newer      winget install Python.Python.3.11   (tick 'Add python.exe to PATH')" }
if (-not (Have "node") -or -not (Have "npm")) { $missing += "Node.js LTS (with npm)       winget install OpenJS.NodeJS.LTS" }
if (-not (Have "ffmpeg") -or -not (Have "ffprobe")) { $missing += "FFmpeg (ffmpeg + ffprobe)   winget install Gyan.FFmpeg" }
if ($missing.Count -gt 0) {
    Write-Host "Missing, install them, then open a NEW terminal and run Setup.ps1 again:" -ForegroundColor Yellow
    $missing | ForEach-Object { Write-Host "  - $_" }
    exit 1
}
Write-Host "Python, Node.js and FFmpeg found."
if (-not (Have "claude")) { Write-Host "NOTE: Claude Code (command 'claude') was not found. Install it and sign in, or give the app an Anthropic API key in Settings, before running the pipeline." -ForegroundColor Yellow }
if (-not (Get-ChildItem "C:\Program Files\Adobe" -Directory -Filter "Adobe Premiere Pro*" -ErrorAction SilentlyContinue)) { Write-Host "NOTE: Adobe Premiere Pro was not found in C:\Program Files\Adobe (the panel is still installed)." -ForegroundColor Yellow }

Step "2/6 Backend (Python environment)"
$venv = Join-Path $app "backend\.venv"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) { & python -m venv $venv }
$py = Join-Path $venv "Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r (Join-Path $app "backend\requirements.txt")
& $py -c "import fastapi, faster_whisper, numpy; print('backend packages OK')"

Step "3/6 Interface (npm)"
if ($SkipFrontend) { Write-Host "Skipped (-SkipFrontend)." }
else {
    Push-Location $app
    try {
        npm ci
        if (-not (Test-Path "node_modules\electron\dist")) { node node_modules\electron\install.js }
        npm run build:web
    } finally { Pop-Location }
}

Step "4/6 Premiere panel (ANM Video Assistant)"
if ($SkipPanel) { Write-Host "Skipped (-SkipPanel)." } else { & powershell -ExecutionPolicy Bypass -File (Join-Path $panel "install.ps1") }

Step "5/6 Desktop shortcut"
if ($SkipShortcut) { Write-Host "Skipped (-SkipShortcut)." } else { try {
    $lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Wildlife AI Editor.lnk"
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = Join-Path $env:WINDIR "System32\wscript.exe"
    $s.Arguments = '"' + (Join-Path $app "Start.vbs") + '"'
    $s.WorkingDirectory = $app
    $s.Save()
    Write-Host "Created: $lnk"
} catch { Write-Host "Shortcut not created ($($_.Exception.Message)). Start the app with wildlife-ai-editor\Start.vbs." -ForegroundColor Yellow } }

Step "6/6 Auto SFX analysis environment"
if ($WithSfxEnv) { & powershell -ExecutionPolicy Bypass -File (Join-Path $app "scripts\setup_sfx_env.ps1") }
else { Write-Host "Skipped. Only needed for Auto SFX (footage analysis). Later: powershell -ExecutionPolicy Bypass -File wildlife-ai-editor\scripts\setup_sfx_env.ps1" }

Write-Host ""
Write-Host "Setup finished." -ForegroundColor Green
Write-Host "1) Restart Premiere Pro, then open Window > Extensions > ANM Video Assistant."
Write-Host "2) Start the app from the desktop shortcut. In Settings choose the workspace folder, the SFX library folder and sign in to Claude."
