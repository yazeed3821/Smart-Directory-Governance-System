param([string]$Mode = "windowed")

python -m pip install --upgrade pyinstaller
if ($LASTEXITCODE -ne 0) { Write-Host "Could not install PyInstaller. Check the internet connection."; exit 1 }

$args2 = @("--noconfirm", "--clean", "--name", "SDGS", "--paths", "src",
           "--add-data", "src/schema.sql;.")
if ($Mode -ne "console") { $args2 += "--windowed" }
if (Test-Path "sdgs.ico") {
    $args2 += @("--icon", "sdgs.ico", "--add-data", "sdgs.ico;.")
} else {
    Write-Host "sdgs.ico was not found in the project root: building without an icon."
}
$args2 += "main.py"

python -m PyInstaller @args2
if ($LASTEXITCODE -ne 0) { Write-Host "Build failed."; exit 1 }
Write-Host ""
Write-Host "Done. Run:  dist\SDGS\SDGS.exe"