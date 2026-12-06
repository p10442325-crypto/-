$ErrorActionPreference = "Stop"

Write-Host "Installing the project and PyInstaller..."
py -3.11 -m pip install -e . pyinstaller

Write-Host "Running tests..."
py -3.11 -m unittest discover -s tests -v

Write-Host "Building the Windows GUI executable..."
py -3.11 -m PyInstaller --noconfirm --clean --windowed --onefile --name 3DMigotoModOptimizer --paths src src/mod_optimizer/__main__.py

Write-Host ""
Write-Host "Build completed:"
Write-Host (Join-Path (Get-Location) "dist\3DMigotoModOptimizer.exe")
