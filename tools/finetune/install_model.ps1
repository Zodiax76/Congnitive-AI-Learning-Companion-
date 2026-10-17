<#
.SYNOPSIS
  Add the fine-tuned tutor model to the Companion's own Ollama, and score it.

.DESCRIPTION
  After the Colab notebook (finetune\companion_finetune.ipynb), download
  "My Drive -> companion-finetune" (not its checkpoints folder) and put its
  contents in
      ..\CognitiveCompanion-env\models\companion-gemma3-4b-ft\
  so that folder holds the .gguf file and the Modelfile. Then, in the
  CognitiveCompanion folder:
      .\tools\finetune\install_model.ps1

  It creates the model "companion-gemma3:4b-ft" in the Companion's Ollama
  (port 11435, models in CognitiveCompanion-env\ollama-models) - never another
  project's - reports how Ollama tokenises text for it, and runs
  tools\finetune\eval_companion.py on the test set. The report goes to
  finetune\results\, next to the stock model's for comparison.

  To use it in the app afterwards, set COMPANION_LLM=companion-gemma3:4b-ft in
  .env and restart.

.PARAMETER Folder
  Where the .gguf and Modelfile are. Default: ..\CognitiveCompanion-env\models\companion-gemma3-4b-ft
.PARAMETER Name
  The Ollama model name to create. Default: companion-gemma3:4b-ft
.PARAMETER Data
  The test file to score, relative to the repository. Default: v1's finetune\dataset\companion_test.jsonl
  (124 examples). For a model trained on dataset v2: finetune\dataset\companion2_test.jsonl (204).
.PARAMETER Limit
  Score only the first N test examples (all 124 take one to three hours on this PC's CPU).
.PARAMETER SkipEval
  Create the model and run the tokeniser check, but don't score it.
#>
[CmdletBinding()]
param(
    [string]$Folder = "",
    [string]$Name = "companion-gemma3:4b-ft",
    [string]$Data = "",
    [int]$Limit = 0,
    [switch]$SkipEval
)

$ErrorActionPreference = "Continue"
$Repo   = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$EnvDir = Join-Path (Split-Path -Parent $Repo) "CognitiveCompanion-env"
if (-not $Folder) { $Folder = Join-Path $EnvDir "models\companion-gemma3-4b-ft" }
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
$Port   = if ($env:COMPANION_OLLAMA_PORT) { $env:COMPANION_OLLAMA_PORT } else { "11435" }

function Fail([string]$msg) { Write-Host "  $msg" -ForegroundColor Red; exit 1 }

Write-Host "Installing the fine-tuned Companion tutor model" -ForegroundColor White
Write-Host "  from   $Folder"
Write-Host "  as     $Name  (Companion's Ollama, port $Port)"

if (-not (Test-Path $Folder)) { Fail "No folder $Folder. Put the files from Google Drive there first." }
$gguf = Get-ChildItem $Folder -Filter *.gguf | Where-Object { $_.Name -notmatch "mmproj" } |
        Sort-Object Length -Descending | Select-Object -First 1
if (-not $gguf) { Fail "No .gguf file in $Folder." }
$modelfile = Join-Path $Folder "Modelfile"
if (-not (Test-Path $modelfile)) { Fail "No Modelfile in $Folder (the notebook writes one beside the .gguf)." }
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) { Fail "Ollama is not installed (https://ollama.com)." }
if (-not (Test-Path $Python)) { Fail "No virtual environment at $Python. Run the Companion's setup first." }

# The Modelfile says FROM ./<file>.gguf; make sure that is the file actually here.
$text = [IO.File]::ReadAllText($modelfile)
if ($text -notmatch [regex]::Escape($gguf.Name)) {
    $text = $text -replace "(?m)^FROM .*$", ("FROM ./" + $gguf.Name)
    [IO.File]::WriteAllText($modelfile, $text)
    Write-Host "  pointed the Modelfile at $($gguf.Name)"
}

# The Companion's own Ollama instance; start_ollama.bat starts it with the right port and model folder.
try { Invoke-RestMethod "http://127.0.0.1:$Port/api/version" -TimeoutSec 3 | Out-Null }
catch {
    Write-Host "  starting the Companion's Ollama..."
    & cmd /c (Join-Path $Repo "start_ollama.bat")
}
try { Invoke-RestMethod "http://127.0.0.1:$Port/api/version" -TimeoutSec 5 | Out-Null }
catch { Fail "The Companion's Ollama is not answering on port $Port." }

# `ollama create` talks to the instance named by OLLAMA_HOST, and resolves FROM ./ relative to the current folder.
$env:OLLAMA_HOST = "127.0.0.1:$Port"
Push-Location $Folder
& ollama create $Name -f Modelfile
$created = $LASTEXITCODE
Pop-Location
if ($created -ne 0) { Fail "ollama create failed (exit $created) - see its output above." }
Write-Host "  created $Name" -ForegroundColor Green

$env:COMPANION_OLLAMA_HOST = "http://127.0.0.1:$Port"
$env:COMPANION_ENGINE = "ollama"
Push-Location $Repo
& $Python -m tools.finetune.eval_companion --model $Name --probe-only
if (-not $SkipEval) {
    Write-Host "`nScoring it on the test set (one to three hours on this PC)..." -ForegroundColor White
    $evalArgs = @("-m", "tools.finetune.eval_companion", "--model", $Name)
    if ($Data) { $evalArgs += @("--data", $Data) }
    if ($Limit -gt 0) { $evalArgs += @("--limit", "$Limit") }
    & $Python @evalArgs
}
$code = $LASTEXITCODE
Pop-Location
exit $code
