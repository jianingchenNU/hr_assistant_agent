# One-command, token-free wiring check (R3 Block D).
# Runs: pytest tests/ -q, agent.rag --rebuild, the retrieval eval for the default
# retriever (hybrid), the checker eval, and evals/run_evals.py --dry-run.
# No paid LLM call is made. Requires .env with MCP_PYTHON + MCP_SERVER_CWD set
# (see README.md Setup), this project's own .venv with the [dense] extra, and the
# embedding model downloaded once (python -m agent.rag --download-model).

$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "[smoke] Project venv not found at $python" -ForegroundColor Red
    Write-Host "        Run: python -m venv .venv; ./.venv/Scripts/pip install -e `".[dev]`""
    exit 1
}

function Invoke-SmokeStep {
    param([string]$Name, [string[]]$PythonArgs)
    Write-Host "`n=== $Name ===" -ForegroundColor Cyan
    & $python @PythonArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host "`n[smoke] FAILED at: $Name (exit $LASTEXITCODE)" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

Push-Location $repoRoot
try {
    Invoke-SmokeStep -Name "pytest (no-LLM unit tests)" -PythonArgs @("-m", "pytest", "tests/", "-q")
    Invoke-SmokeStep -Name "policy index rebuild" -PythonArgs @("-m", "agent.rag", "--rebuild")
    Invoke-SmokeStep -Name "retrieval eval, hybrid (no LLM)" -PythonArgs @("evals/run_retrieval_eval.py", "--retriever", "hybrid")
    Invoke-SmokeStep -Name "checker eval (no LLM)" -PythonArgs @("evals/run_checker_eval.py")
    Invoke-SmokeStep -Name "eval wiring dry-run (no paid call)" -PythonArgs @("evals/run_evals.py", "--dry-run", "--split", "all")
    Write-Host "`n[smoke] ALL GREEN - pytest + rebuild + retrieval eval + checker eval + dry-run passed, no paid call made." -ForegroundColor Green
}
finally {
    Pop-Location
}
