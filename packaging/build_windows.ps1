# Run in a separate Windows virtual environment (python.org Python 3.14 amd64 as locked in requirements-build.txt). The script installs the hash-pinned lock first.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$kitRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if ($env:OS -ne 'Windows_NT') { throw 'Build this Windows release on Windows.' }
Push-Location -LiteralPath $kitRoot
try {
    $versionText = Get-Content -LiteralPath 'kit/__init__.py' -Raw
    if ($versionText -notmatch '__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"') {
        throw 'No release version found in kit/__init__.py.'
    }
    $kitVersion = $Matches[1]
    # The program ships this interpreter and its TLS library: refuse a Python without the CVE-2026-115557 certificate denylist or an OpenSSL older than the 3.5 LTS.
    python -B -c "import ssl, sys; sys.exit(0 if sys.version_info >= (3, 14, 10) and ssl.OPENSSL_VERSION_INFO >= (3, 5) else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'Build with python.org Python 3.14.10 or newer (OpenSSL 3.5 or newer); see packaging/requirements-build.txt.' }
    python -B -m pip install --require-hashes --no-deps -r packaging/requirements-build.txt
    if ($LASTEXITCODE -ne 0) { throw 'Hash-pinned build install failed.' }
    python -B -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'pip check failed.' }
    python -B packaging/icon/make_icon.py
    if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed.' }
    python -B -m PyInstaller --clean --noconfirm --distpath dist --workpath build packaging/NoahEdgeKit.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
    $appFolder = Join-Path $kitRoot 'dist/NoahEdgeKit'
    $guideFolder = Join-Path $appFolder 'docs'
    New-Item -ItemType Directory -Path (Join-Path $guideFolder 'images') -Force | Out-Null
    foreach ($doc in @('USER_GUIDE.md', 'APP.md', 'LIVE.md', 'ACCESS.md', 'BASIS.md', 'RELEASE_VERIFY.md', 'images/window.png')) {
        Copy-Item -LiteralPath (Join-Path $kitRoot "docs/$doc") -Destination (Join-Path $guideFolder $doc)
    }
    foreach ($doc in @('README.md', 'DISCLAIMER.md', 'LICENSE.txt')) {
        Copy-Item -LiteralPath (Join-Path $kitRoot $doc) -Destination $appFolder
    }
    $releaseZip = Join-Path $kitRoot "dist/NoahEdgeKit-$kitVersion-windows.zip"
    Compress-Archive -LiteralPath $appFolder -DestinationPath $releaseZip -Force
    Get-FileHash -Algorithm SHA256 -LiteralPath $releaseZip, (Join-Path $appFolder 'NoahEdgeKit.exe') |
        Format-List Algorithm, Hash, Path
} finally {
    Pop-Location
}
