param(
    [Parameter(Mandatory = $true)]
    [string]$PythonExecutable
)

$ErrorActionPreference = "Stop"

if ($env:OS -ne "Windows_NT") {
    throw "The portable Windows package must be built on Windows."
}
$projectRoot = Split-Path -Parent $PSScriptRoot
$guiserverRoot = Join-Path $projectRoot "makemkvcon-guiserver"
$dvdcompareRoot = Join-Path $projectRoot "dvdcompare-scraper"
$guiserverEntryPoint = Join-Path $guiserverRoot "makemkvcon_guiserver\__main__.py"
$entryPoint = Join-Path $projectRoot "src\discpilot\main.py"
$distRoot = Join-Path $projectRoot "dist"
$appRoot = Join-Path $distRoot "DiscPilot"
$toolsRoot = Join-Path $appRoot "tools"
$zipPath = Join-Path $distRoot "DiscPilot-windows-x64.zip"
$buildRoot = Join-Path $projectRoot "build\windows"
$workRoot = Join-Path $buildRoot "work"
$specRoot = Join-Path $buildRoot "spec"
$cliWorkRoot = Join-Path $buildRoot "guiserver-work"
$cliSpecRoot = Join-Path $buildRoot "guiserver-spec"

if (-not (Test-Path (Join-Path $guiserverRoot "makemkvcon_guiserver"))) {
    throw "Missing the guiserver package at: $guiserverRoot"
}
if (-not (Test-Path (Join-Path $dvdcompareRoot "src\dvdcompare"))) {
    throw "Missing the dvdcompare-scraper package at: $dvdcompareRoot"
}
if (-not (Test-Path $guiserverEntryPoint)) {
    throw "Missing the guiserver CLI entry point at: $guiserverEntryPoint"
}
if (-not (Test-Path $entryPoint)) {
    throw "Missing the DiscPilot entry point at: $entryPoint"
}
if (-not (Test-Path $PythonExecutable)) {
    throw "Python was not found at: $PythonExecutable"
}
$python = (Resolve-Path $PythonExecutable).Path

& $python -c "import struct, sys; sys.exit(0 if sys.platform == 'win32' and struct.calcsize('P') == 8 and sys.version_info >= (3, 9) and sys.prefix != sys.base_prefix else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "The build environment must use 64-bit Python 3.9 or later."
}

Write-Host "Installing DiscPilot and its bundled guiserver and dvdcompare-scraper packages..."
& $python -m pip install $projectRoot
if ($LASTEXITCODE -ne 0) {
    throw "Could not install DiscPilot into the active Python environment."
}

& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) {
    throw 'PyInstaller is unavailable. Run: python -m pip install "pyinstaller>=6.10"'
}

New-Item -ItemType Directory -Force -Path $distRoot, $workRoot, $specRoot, $cliWorkRoot, $cliSpecRoot | Out-Null
if (Test-Path $appRoot) {
    Remove-Item -Recurse -Force $appRoot
}
if (Test-Path $zipPath) {
    Remove-Item -Force $zipPath
}

$pyInstallerArgs = @(
    "--noconfirm",
    "--clean",
    "--onedir",
    "--windowed",
    "--name", "DiscPilot",
    "--exclude-module", "PySide6.QtNetwork",
    "--exclude-module", "PySide6.QtSvg",
    "--paths", (Join-Path $projectRoot "src"),
    "--paths", $guiserverRoot,
    "--paths", (Join-Path $dvdcompareRoot "src"),
    "--collect-submodules", "makemkvcon_guiserver",
    "--collect-submodules", "dvdcompare",
    "--add-data", ((Join-Path $projectRoot "src\discpilot\assets\rip_icon.png") + ";discpilot/assets"),
    "--distpath", $distRoot,
    "--workpath", $workRoot,
    "--specpath", $specRoot,
    $entryPoint
)

Write-Host "Building the windowed DiscPilot application..."
& $python -m PyInstaller @pyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed to build DiscPilot."
}

New-Item -ItemType Directory -Force -Path $toolsRoot | Out-Null
$cliPyInstallerArgs = @(
    "--noconfirm",
    "--clean",
    "--onefile",
    "--console",
    "--name", "makemkvcon-guiserver",
    "--exclude-module", "PySide6.QtNetwork",
    "--exclude-module", "PySide6.QtSvg",
    "--paths", $guiserverRoot,
    "--distpath", $toolsRoot,
    "--workpath", $cliWorkRoot,
    "--specpath", $cliSpecRoot,
    $guiserverEntryPoint
)

Write-Host "Building the standalone guiserver command-line executable..."
& $python -m PyInstaller @cliPyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed to build the guiserver CLI."
}

$licensesRoot = Join-Path $appRoot "licenses"
New-Item -ItemType Directory -Force -Path $licensesRoot | Out-Null
Copy-Item (Join-Path $projectRoot "LICENSE") (Join-Path $licensesRoot "DiscPilot-MIT.txt")
Copy-Item (Join-Path $guiserverRoot "LICENSE") (Join-Path $licensesRoot "makemkvcon-guiserver-MIT.txt")

@'
DiscPilot portable for Windows

Extract this archive and run DiscPilot\DiscPilot.exe. MakeMKV must be installed
separately; it is not included in this archive.

The standalone command-line client is at DiscPilot\tools\makemkvcon-guiserver.exe.
For example, from PowerShell in the DiscPilot folder:

  .\tools\makemkvcon-guiserver.exe info disc:0

If DiscPilot cannot find MakeMKV, set the MAKEMKVCON environment variable to
the full path of makemkvcon64.exe, then launch DiscPilot.exe again.

See licenses\THIRD_PARTY_NOTICES.txt for bundled third-party components.
'@ | Set-Content -Encoding utf8 (Join-Path $appRoot "README.txt")

@'
DiscPilot bundles PySide6 / Qt for Python.
Qt for Python licensing information: https://doc.qt.io/qtforpython-6/licenses.html

MakeMKV is not included in this package and must be obtained and installed
separately. Review applicable component licenses and notices before
redistributing this package.
'@ | Set-Content -Encoding utf8 (Join-Path $licensesRoot "THIRD_PARTY_NOTICES.txt")

# Trim unused PySide6 files to reduce archive size and file count
$internalPySide = Join-Path $appRoot "_internal\PySide6"
$itemsToRemove = @(
    (Join-Path $internalPySide "opengl32sw.dll"),
    (Join-Path $internalPySide "translations"),
    (Join-Path $internalPySide "plugins\iconengines"),
    (Join-Path $internalPySide "plugins\networkinformation")
)

foreach ($item in $itemsToRemove) {
    if (Test-Path $item) {
        Remove-Item -Recurse -Force $item
    }
}

Compress-Archive -Path $appRoot -DestinationPath $zipPath -CompressionLevel Optimal
Write-Host "Created portable package: $zipPath"
