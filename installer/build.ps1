# Builds the Windows installer: dist\ScreenReplay-Setup-<version>.exe
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1
# Needs Python 3.11+ (py launcher or python on PATH) and Inno Setup 6 (winget install JRSoftware.InnoSetup).
# The same script runs in GitHub Actions (.github/workflows/release.yml)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$venv = Join-Path $PSScriptRoot ".venv-build"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) {
    if ($env:BUILD_PYTHON) { & $env:BUILD_PYTHON -m venv $venv }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $venv }
    else { & python -m venv $venv }
    if ($LASTEXITCODE) { throw "venv failed" }
}
& $py -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller
if ($LASTEXITCODE) { throw "pip failed" }

$version = (& $py -c "import version; print(version.__version__)").Trim()
$build = Join-Path $PSScriptRoot "build"
New-Item -ItemType Directory -Force $build | Out-Null
& $py installer\make_icon.py installer\app.ico
& $py installer\version_info.py (Join-Path $build "version_info.txt")
if ($LASTEXITCODE) { throw "icon/version failed" }

& $py -m PyInstaller --noconfirm --clean --distpath (Join-Path $build "dist") --workpath (Join-Path $build "work") installer\screen_replay.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found: winget install JRSoftware.InnoSetup" }
& $iscc /Qp "/DAppVersion=$version" installer\setup.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "Installer: dist\ScreenReplay-Setup-$version.exe"
