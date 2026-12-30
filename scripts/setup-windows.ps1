# Run manually from a trusted checkout. No changes to PATH, the vault, or system Python.
[CmdletBinding()]
param(
    [string]$Python = 'python',
    [switch]$Lite,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $venv = Join-Path $root '.venv\Scripts\python.exe'
    $exists = Test-Path -LiteralPath $venv -PathType Leaf
    if (!$exists -and (Test-Path -LiteralPath '.venv')) {
        throw 'Existing .venv is not a Windows environment. Use a separate Windows checkout.'
    }
    if (!$exists -and $CheckOnly) { throw 'No .venv. Run setup without -CheckOnly first.' }
    $exe = if ($exists) { $venv } else { $Python }
    $version = & $exe -c 'import sys; print(sys.version_info.major*100 + sys.version_info.minor)'
    if ($LASTEXITCODE -ne 0 -or [int]$version -lt 310) {throw 'Python 3.10+ is required.'}
    if (!$Lite -and [int]$version -ge 313) {
        throw 'For OCR use Python 3.11 in a fresh checkout. For text PDFs only, pass -Lite. Existing .venv is never replaced.'
    }
    if (!$exists) {
        & $Python -m venv .venv
        if ($LASTEXITCODE -ne 0) {throw 'Could not create the virtual environment.'}
    }
    # A python.exe at the expected path alone does not prove isolation.
    & $venv -I -c 'import os,sys; sys.exit(0 if sys.prefix != sys.base_prefix and os.path.samefile(sys.prefix, sys.argv[1]) else 1)' (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) {throw 'Expected an isolated .venv in the selected backend folder. No packages were installed.'}
    if (!$CheckOnly) {
        if ($env:PIP_TARGET -or $env:PIP_PREFIX -or $env:PIP_USER) {
            throw 'External pip destination detected. Check PIP_TARGET, PIP_PREFIX or PIP_USER before installing.'
        }
        $package = if ($Lite) { '.' } else { '.[ocr]' }
        & $venv -I -m pip --require-virtualenv install -e $package
        if ($LASTEXITCODE -ne 0) {throw 'Dependency installation failed. Check the pip output above, package index access, proxy and Python version. Retry in this folder after fixing the cause.'}
    }
    & $venv -I -m pip check
    if ($LASTEXITCODE -ne 0) {throw 'Dependency conflicts detected.'}
    & $venv -X utf8 -c 'import sys, seu_pulse.desktop, seu_pulse.model_client, pypdfium2, lxml.etree; print(sys.version)'
    if ($LASTEXITCODE -ne 0) {throw 'Core import failed.'}
    if (!$Lite) {
        & $venv -X utf8 -c 'from rapidocr_onnxruntime import RapidOCR; from PIL import Image'
        if ($LASTEXITCODE -ne 0) {throw 'OCR import failed.'}
    }
    Write-Host "SEU Pulse backend folder: $root"
} finally {
    Pop-Location
}
