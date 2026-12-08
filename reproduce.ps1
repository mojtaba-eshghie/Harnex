# Reproduce the offline results of the paper (Windows PowerShell, Python 3.11 through the py launcher).
#   .\reproduce.ps1             quick: tests, the worked release example, RQ1 on 20 pairs      (~50 s)
#   .\reproduce.ps1 -smoke      tests and the worked release example only                     (~40 s)
#   .\reproduce.ps1 -full       tests, example, all offline experiments RQ1-RQ4, comparison   (~46 min)
#   .\reproduce.ps1 -timed      the timed experiments                                         (~96 min)
#   .\reproduce.ps1 -noInstall  skip the pip install step (dependencies already installed)
# Set $env:PYTHON to a python.exe to bypass the py launcher. Live case study: experiments/live/README.md.
param([switch]$smoke, [switch]$full, [switch]$timed, [switch]$noInstall)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

$mode = "quick"
if ($smoke) { $mode = "smoke" }
if ($full) { $mode = "full" }
if ($timed) { $mode = "timed" }

if ($env:PYTHON) { $py = @($env:PYTHON) }
elseif (Get-Command py -ErrorAction SilentlyContinue) { $py = @("py", "-3.11") }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $py = @("python") }
else {
    Write-Host "ERROR: neither the py launcher nor python was found. Install Python 3.11 from python.org, or set `$env:PYTHON."
    exit 1
}
$exe = $py[0]; $pre = @(); if ($py.Count -gt 1) { $pre = $py[1..($py.Count - 1)] }

& $exe @pre -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: '$($py -join ' ')' is not Python 3.11 or newer (or not installed). Install Python 3.11, or set `$env:PYTHON to a python.exe of version 3.11+."
    exit 1
}
$ver = & $exe @pre -c "import platform; print(platform.python_version())"
Write-Host "reproduce.ps1: mode=$mode, python=$($py -join ' ') ($ver)"

if (-not $noInstall) {
    Write-Host "installing the package and its test/experiment dependencies: $($py -join ' ') -m pip install -e "".[test,experiments]"""
    & $exe @pre -m pip install -q -e ".[test,experiments]"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: pip install failed. Install the dependencies yourself (see README.md, Requirements) and re-run with -noInstall."
        exit $LASTEXITCODE
    }
}
& $exe @pre run_all.py $mode
exit $LASTEXITCODE
