# Build standalone Kempt Windows distribution and optional Inno Setup installer
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "[1/4] Checking PyInstaller..."
python -m PyInstaller --version | Out-Null

Write-Host "[2/4] Building standalone Kempt bundle..."
python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --name Kempt `
    --icon assets\icon.ico `
    --add-data "src\kempt\gui\frontend;kempt\gui\frontend" `
    --add-data "assets\icon.ico;assets" `
    --hidden-import win32com.client `
    --hidden-import winotify `
    --hidden-import send2trash.win.modern `
    src\kempt\__main__.py

Write-Host "[3/4] Generating SHA-256 manifest..."
$ExePath = Join-Path $Root "dist\Kempt\Kempt.exe"
$Hash = (Get-FileHash $ExePath -Algorithm SHA256).Hash
"$Hash  Kempt.exe" | Out-File -Encoding utf8 (Join-Path $Root "dist\Kempt\SHA256SUMS.txt")

Write-Host "[4/4] Checking for Inno Setup (ISCC.exe)..."
$Iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
if ($Iscc) {
    & $Iscc.Source (Join-Path $PSScriptRoot "kempt.iss")
    Write-Host "Installer built in dist\installer\"
} else {
    Write-Host "ISCC.exe not found; standalone app ready in dist\Kempt\"
}
