#!/usr/bin/env pwsh
$ErrorActionPreference = "Stop"
$ROOT = Split-Path -Parent $MyInvocation.MyCommand.Definition

$PrevNodeOptions = $env:NODE_OPTIONS
$PrevPythonUtf8 = $env:PYTHONUTF8
$PrevPythonIoEncoding = $env:PYTHONIOENCODING
$ExitCode = 0

try {
    if (-not $env:NODE_OPTIONS) {
        $env:NODE_OPTIONS = "--max-old-space-size=8192"
    }
    if (-not $env:PYTHONUTF8) {
        $env:PYTHONUTF8 = "1"
    }
    if (-not $env:PYTHONIOENCODING) {
        $env:PYTHONIOENCODING = "utf-8"
    }

    $Candidates = @(
        (Join-Path $ROOT "joshua_os\venv\Scripts\python.exe"),
        (Join-Path $ROOT "..\..\joshua_os\venv\Scripts\python.exe"),
        (Join-Path $ROOT "joshua_os/venv/bin/python3"),
        (Join-Path $ROOT "../../joshua_os/venv/bin/python3")
    )

    $VENV_PY = $null
    foreach ($cand in $Candidates) {
        if (Test-Path -LiteralPath $cand) {
            $VENV_PY = (Resolve-Path -LiteralPath $cand).Path
            break
        }
    }
    if (-not $VENV_PY) {
        $VENV_PY = "python"
    }

    $CLI_SCRIPT = Join-Path $ROOT "joshua_os\.aim_core\aim_cli.py"
    & $VENV_PY $CLI_SCRIPT @args
    $ExitCode = if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } else { 0 }
} finally {
    $env:NODE_OPTIONS = $PrevNodeOptions
    $env:PYTHONUTF8 = $PrevPythonUtf8
    $env:PYTHONIOENCODING = $PrevPythonIoEncoding
}
exit $ExitCode
