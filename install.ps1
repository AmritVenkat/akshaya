# One-command install for Akshaya on Windows.
# Run from the repo folder:  powershell -ExecutionPolicy Bypass -File .\install.ps1
# Optional: -NoRobot -NoVoice to skip the floating robot / push-to-talk extras.
param([switch]$NoRobot, [switch]$NoVoice)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

Step "Checking Python 3.11+"
$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { $python = "py"; $pyArgs = @("-3.12") } else { $python = "python"; $pyArgs = @() }
& $python @pyArgs -c "import sys; assert sys.version_info >= (3, 11), sys.version" 2>$null
if ($LASTEXITCODE -ne 0) { $pyArgs = @(); & $python -c "import sys; assert sys.version_info >= (3, 11)" }
if ($LASTEXITCODE -ne 0) { throw "Install Python 3.12 from python.org first." }

Step "Creating .venv"
if (-not (Test-Path .venv)) { & $python @pyArgs -m venv .venv }
$venvPy = ".\.venv\Scripts\python.exe"
& $venvPy -m pip install -q --upgrade pip

$extras = @("dev")
if (-not $NoRobot) { $extras += "robot" }
if (-not $NoVoice) { $extras += "voice" }
Step "Installing Akshaya [$($extras -join ',')]"
& $venvPy -m pip install -q -e ".[$($extras -join ',')]"

Step "Local model (Ollama)"
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    ollama pull llama3.2:3b
    ollama pull nomic-embed-text
} else {
    Write-Host "Ollama not found. Install it from https://ollama.com, then run: ollama pull llama3.2:3b" -ForegroundColor Yellow
}

Step "Setting up ~/.akshaya"
& .\.venv\Scripts\akshaya.exe init

Step "Adding ~/.akshaya/bin to your PATH"
$bin = Join-Path $HOME ".akshaya\bin"
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";") -notcontains $bin) {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$bin", "User")
    Write-Host "Added. Open a new terminal for 'akshaya' to work everywhere."
} else { Write-Host "Already on PATH." }

Step "Starting Akshaya"
& .\.venv\Scripts\akshaya.exe daemon start
& .\.venv\Scripts\akshaya.exe doctor

Write-Host "`nNext:" -ForegroundColor Green
Write-Host "  akshaya keys add groq         (free key: console.groq.com)"
Write-Host "  akshaya robot                 (floating robot)"
Write-Host "  akshaya autostart on          (start at sign-in)"
