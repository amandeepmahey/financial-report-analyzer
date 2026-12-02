<#
.SYNOPSIS
    Starts the Financial Report Analyzer Django application using uv.
#>

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " Financial Report Analyzer - Launcher" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

try {
    # Ensure .env exists
    if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
        Copy-Item ".env.example" ".env"
        Write-Host "[INFO] Created .env from .env.example. Set your GEMINI_API_KEY in .env." -ForegroundColor Yellow
    }

    # Check if GEMINI_API_KEY is still placeholder
    if (Test-Path ".env") {
        $envContent = Get-Content ".env" -Raw
        if ($envContent -match "GEMINI_API_KEY=your-google-ai-studio-api-key") {
            Write-Host "[WARN] GEMINI_API_KEY in .env is still set to the placeholder value." -ForegroundColor Yellow
            Write-Host "       Update GEMINI_API_KEY in .env to enable AI responses." -ForegroundColor Yellow
            Write-Host ""
        }
    }

    # Sync dependencies with uv using system Python (avoids Windows Application Control blocks)
    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($uvCmd) {
        Write-Host "[1/3] Syncing dependencies with uv..." -ForegroundColor Green
        $sysPy312 = Join-Path $env:LocalAppData "Programs\Python\Python312\python.exe"
        if (Test-Path $sysPy312) {
            & uv sync --no-managed-python --locked --python $sysPy312
        } else {
            & uv sync --no-managed-python --locked
        }
        if ($LASTEXITCODE -ne 0) {
            throw "uv sync failed with exit code $LASTEXITCODE"
        }
    } else {
        Write-Host "[INFO] 'uv' not found in PATH; using existing .venv." -ForegroundColor Yellow
    }

    $venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPython)) {
        throw "Virtual environment Python not found at $venvPython"
    }

    # Apply database migrations
    Write-Host "[2/3] Applying database migrations..." -ForegroundColor Green
    & $venvPython manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) {
        throw "Database migration failed with exit code $LASTEXITCODE"
    }

    # Open browser after a short delay and start server
    Write-Host "[3/3] Starting Django server at http://127.0.0.1:8000/ ..." -ForegroundColor Green
    Write-Host "      Press Ctrl+C to stop the server." -ForegroundColor DarkGray
    Write-Host ""

    Start-Job -ScriptBlock {
        Start-Sleep -Seconds 2
        Start-Process "http://127.0.0.1:8000/"
    } | Out-Null

    & $venvPython manage.py runserver 127.0.0.1:8000
}
catch {
    Write-Host ""
    Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}
