$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

Write-Host "DoBetter - portable build" -ForegroundColor Green
Write-Host "Installing runtime requirements..."
python -m pip install --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Could not install requirements." }

Write-Host "Running PyInstaller..."
python -m PyInstaller --noconfirm --clean ChessHelper.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

$exe = Join-Path $PSScriptRoot "dist\DoBetter.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "Build finished but $exe was not created."
}

$size = [math]::Round((Get-Item -LiteralPath $exe).Length / 1MB, 1)
Write-Host ""
Write-Host "Built: $exe ($size MB)" -ForegroundColor Green
Write-Host "Double-click the exe to run. It is self-contained; Python is not required."
