# One-click dependency setup for Windows PowerShell
$ErrorActionPreference = "Stop"
$SkillDir = Split-Path -Parent $PSScriptRoot
Write-Host "Setting up Python virtual environment in $SkillDir\.venv ..."
python -m venv "$SkillDir\.venv"
& "$SkillDir\.venv\Scripts\pip.exe" install --upgrade pip
& "$SkillDir\.venv\Scripts\pip.exe" install -r "$SkillDir\requirements.txt"
& "$SkillDir\.venv\Scripts\python.exe" -c "import guitarpro, PIL, numpy, scipy, certifi, yt_dlp; print('All dependencies installed successfully!')"
