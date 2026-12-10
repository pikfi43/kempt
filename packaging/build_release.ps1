# Build standalone Kempt Windows distribution and optional Inno Setup installer
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null

Write-Host "[1/4] Checking PyInstaller..."
python -m PyInstaller --version | Out-Null

Write-Host "[2/4] Building standalone Kempt bundle..."
python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --name Kempt `
    --version-file (Join-Path $PSScriptRoot "version_info_gui.txt") `
    --specpath build `
    --exclude-module PyQt6 `
    --exclude-module PyQt5 `
    --exclude-module IPython `
    --exclude-module matplotlib `
    --exclude-module pytest `
    --icon (Join-Path $Root "assets\icon.ico") `
    --add-data "$(Join-Path $Root 'src\kempt\gui\frontend');kempt\gui\frontend" `
    --add-data "$(Join-Path $Root 'src\kempt\locales');kempt\locales" `
    --add-data "$(Join-Path $Root 'assets\icon.ico');assets" `
    --hidden-import win32com.client `
    --hidden-import winotify `
    --hidden-import send2trash.win.modern `
    (Join-Path $Root "src\kempt\__main__.py")
if ($LASTEXITCODE -ne 0) { throw "GUI build failed with exit code $LASTEXITCODE" }

# The windowed GUI cannot reliably provide stdout for QProcess. Package a
# console worker separately so progress and errors are delivered to the GUI.
python -m PyInstaller `
    --noconfirm `
    --clean `
    --console `
    --onedir `
    --name KemptCLI `
    --version-file (Join-Path $PSScriptRoot "version_info_cli.txt") `
    --specpath build `
    --exclude-module PySide6 `
    --exclude-module shiboken6 `
    --exclude-module PyQt6 `
    --exclude-module PyQt5 `
    --exclude-module IPython `
    --exclude-module matplotlib `
    --exclude-module pytest `
    --icon (Join-Path $Root "assets\icon.ico") `
    --add-data "$(Join-Path $Root 'src\kempt\locales');kempt\locales" `
    --hidden-import win32com.client `
    --hidden-import winotify `
    --hidden-import send2trash.win.modern `
    (Join-Path $Root "src\kempt\__main__.py")
if ($LASTEXITCODE -ne 0) { throw "Worker build failed with exit code $LASTEXITCODE" }
New-Item -ItemType Directory -Force -Path (Join-Path $Root "dist\Kempt\worker") | Out-Null
Move-Item -LiteralPath (Join-Path $Root "dist\KemptCLI") -Destination (Join-Path $Root "dist\Kempt\worker\KemptCLI")

Write-Host "[3/4] Packing dist\Kempt-win64.zip and SHA-256 manifest..."
$ExePath = Join-Path $Root "dist\Kempt\Kempt.exe"
$Hash = (Get-FileHash $ExePath -Algorithm SHA256).Hash
"$Hash  Kempt.exe" | Out-File -Encoding utf8 (Join-Path $Root "dist\Kempt\SHA256SUMS.txt")
$Zip = Join-Path $Root "dist\Kempt-win64.zip"
if (Test-Path $Zip) { Remove-Item $Zip }
Compress-Archive -Path (Join-Path $Root "dist\Kempt") -DestinationPath $Zip
$ZipHash = (Get-FileHash $Zip -Algorithm SHA256).Hash
"$ZipHash  Kempt-win64.zip" | Out-File -Encoding utf8 (Join-Path $Root "dist\Kempt-win64.zip.sha256")

Write-Host "[4/4] Checking for Inno Setup (ISCC.exe)..."
$Iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
if ($Iscc) {
    & $Iscc.Source (Join-Path $PSScriptRoot "kempt.iss")
    Write-Host "Installer built in dist\installer\"
} else {
    Write-Host "ISCC.exe not found; standalone app ready in dist\Kempt\"
}
