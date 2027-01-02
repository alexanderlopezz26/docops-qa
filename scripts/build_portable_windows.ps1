[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "..\artifacts\portable"),
    [string]$PythonPath = "",
    [string]$TesseractDir = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$pythonVersion = "3.14.11"
$embedUrl = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
$embedSha256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
$pipVersion = "26.3"

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$ArgumentList,
        [Parameter(Mandatory = $true)][string]$Description
    )
    & $FilePath @ArgumentList
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw ("{0} exited with code {1}." -f $Description, $code)
    }
}

function Invoke-WindowsApp {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$ArgumentList,
        [Parameter(Mandatory = $true)][string]$Description
    )
    $psi = [System.Diagnostics.ProcessStartInfo]::new($FilePath)
    $psi.UseShellExecute = $false
    foreach ($arg in $ArgumentList) { $null = $psi.ArgumentList.Add($arg) }
    $proc = [System.Diagnostics.Process]::Start($psi)
    $proc.WaitForExit()
    if ($proc.ExitCode -ne 0) {
        throw ("{0} exited with code {1}." -f $Description, $proc.ExitCode)
    }
}

function Invoke-DownloadFile {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$Destination
    )
    $curl = Get-Command "curl.exe" -ErrorAction SilentlyContinue
    if ($curl) {
        & $curl.Source -fSL --retry 5 --retry-all-errors --retry-delay 2 --speed-limit 10000 --speed-time 30 -o $Destination $Url
        if ($LASTEXITCODE -eq 0) { return }
    }
    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
}

function Get-VerifiedDownload {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$Destination,
        [Parameter(Mandatory = $true)][string]$ExpectedSha256
    )
    Write-Host ("Downloading and verifying {0}..." -f [IO.Path]::GetFileName($Destination)) -ForegroundColor Cyan
    Invoke-DownloadFile -Url $Url -Destination $Destination
    $actual = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $ExpectedSha256) {
        Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
        throw ("SHA-256 verification failed for {0}." -f $Url)
    }
}

$repositoryRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$git = Get-Command "git.exe" -ErrorAction SilentlyContinue
if (-not $git) { $git = Get-Command "git" -ErrorAction SilentlyContinue }
if (-not $git) { throw "Git is required to build the portable package from tracked sources." }

& $git.Source -C $repositoryRoot rev-parse --is-inside-work-tree | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Target directory is not a Git repository." }
$commit = (& $git.Source -C $repositoryRoot rev-parse --short=12 HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($commit)) {
    throw "Could not determine Git HEAD commit."
}

$treeLines = & $git.Source -C $repositoryRoot ls-tree -r HEAD
if ($LASTEXITCODE -ne 0) { throw "Could not inspect Git tree." }
foreach ($line in $treeLines) {
    if ($line -match '^120000 blob ') {
        throw "Portable distribution does not allow symlinks in Git tree."
    }
    $tab = $line.IndexOf([char]9)
    if ($tab -lt 0) { continue }
    $trackedPath = $line.Substring($tab + 1).Replace("\", "/")
    if ($trackedPath -match '(?i)(^|/)(\.venv[^/]*|\.runtime|dist)(/|$)' -or
        ($trackedPath -match '(^|/)\.env($|\.)' -and $trackedPath -ne ".env.example") -or
        $trackedPath -match '(?i)(^|/)[^/]+\.(dpapi|secret|pem|key|p12|pfx)$') {
        throw ("Blocked tracked local or sensitive path: {0}" -f $trackedPath)
    }
}

if (-not [string]::IsNullOrWhiteSpace($PythonPath)) {
    $buildPython = $PythonPath
} else {
    $venvPython = Join-Path $repositoryRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        $buildPython = $venvPython
    } else {
        $candidates = @(Get-Command "python.exe" -All -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notlike "*\WindowsApps\*" })
        if ($candidates.Count -eq 0) { throw "Python 3.10+ x64 with pip is required on the build machine." }
        $buildPython = $candidates[0].Source
    }
}
Invoke-Checked -FilePath $buildPython -ArgumentList @("-m", "pip", "--version") -Description "pip availability check"

$cscPath = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $cscPath -PathType Leaf)) {
    throw "Built-in Windows .NET Framework csc.exe was not found at $cscPath."
}

$outputRoot = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $outputRoot -Force | Out-Null
$packageName = "DocOps-Portable-Windows-x64"
$zipPath = Join-Path $outputRoot ($packageName + ".zip")
$checksumPath = $zipPath + ".sha256"

$stage = Join-Path ([IO.Path]::GetTempPath()) ("docops-portable-" + [guid]::NewGuid().ToString("N"))
$sourceArchive = Join-Path $stage "source.zip"
$sourceRoot = Join-Path $stage "source"
$packageRoot = Join-Path $stage $packageName
$appRoot = Join-Path $packageRoot "app"
$runtimeRoot = Join-Path $packageRoot "runtime"
$wheelhouse = Join-Path $stage "wheelhouse"
$sitePackages = Join-Path $runtimeRoot "Lib\site-packages"
$embedPackage = Join-Path $stage "python-3.14.11-embed-amd64.zip"
$stagedZip = Join-Path $stage ($packageName + ".zip")

try {
    New-Item -ItemType Directory -Path $sourceRoot, $appRoot, $wheelhouse, $sitePackages -Force | Out-Null

    Write-Host ("Exporting tracked sources from commit {0}..." -f $commit) -ForegroundColor Cyan
    & $git.Source -C $repositoryRoot archive --format=zip "--prefix=DocOps/" "--output=$sourceArchive" HEAD
    if ($LASTEXITCODE -ne 0) { throw "git archive failed." }
    Expand-Archive -LiteralPath $sourceArchive -DestinationPath $sourceRoot -Force
    $archiveRoot = Join-Path $sourceRoot "DocOps"
    if (-not (Test-Path -LiteralPath $archiveRoot -PathType Container)) {
        throw "Source archive is missing DocOps/ root folder."
    }

    foreach ($entry in Get-ChildItem -LiteralPath $archiveRoot -Force) {
        Copy-Item -LiteralPath $entry.FullName -Destination $appRoot -Recurse -Force
    }

    # Exclude dev/test/build-only directories and internal documents from runtime app payload
    foreach ($relative in @(
        ".github", ".gitignore", ".gitattributes", "tests", "launcher", "data", "dist",
        "scripts\build_portable_windows.ps1", "AGENTS.md", "PORTFOLIO_GUIDE.md",
        "PROJECT_PLAN.md", "TASKS.md", "DESIGN.md"
    )) {
        $path = Join-Path $appRoot $relative
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Recurse -Force
        }
    }

    foreach ($forbidden in @("AGENTS.md", "DESIGN.md", "PORTFOLIO_GUIDE.md", "PROJECT_PLAN.md", "TASKS.md", ".github")) {
        if (Test-Path -LiteralPath (Join-Path $appRoot $forbidden)) {
            throw ("Forbidden internal development artifact found in portable payload: {0}" -f $forbidden)
        }
    }

    foreach ($required in @("manage.py", "docops_server.py", "requirements-portable.txt", "config", "documents", "templates", "static", "locale")) {
        if (-not (Test-Path -LiteralPath (Join-Path $appRoot $required))) {
            throw ("Missing required application payload: {0}" -f $required)
        }
    }

    Get-VerifiedDownload -Url $embedUrl -Destination $embedPackage -ExpectedSha256 $embedSha256
    Expand-Archive -LiteralPath $embedPackage -DestinationPath $runtimeRoot -Force

    $pthFile = Get-ChildItem -LiteralPath $runtimeRoot -Filter "python*._pth" -File | Select-Object -First 1
    if (-not $pthFile) { throw "Embeddable Python archive is missing its ._pth file." }
    $pthLines = @(
        "python314.zip",
        ".",
        "Lib\site-packages",
        "..\app",
        "import site"
    )
    [IO.File]::WriteAllLines($pthFile.FullName, $pthLines, [Text.Encoding]::ASCII)

    Write-Host "Downloading Windows x64 wheels for embedded CPython 3.14.11..." -ForegroundColor Cyan
    $targetArgs = @(
        "--only-binary=:all:",
        "--platform", "win_amd64",
        "--python-version", $pythonVersion,
        "--implementation", "cp",
        "--abi", "cp314",
        "--disable-pip-version-check"
    )
    $downloadArgs = @("-m", "pip", "download") + $targetArgs + @(
        "--dest", $wheelhouse,
        "-r", (Join-Path $appRoot "requirements-portable.txt"),
        ("pip==" + $pipVersion)
    )
    Invoke-Checked -FilePath $buildPython -ArgumentList $downloadArgs -Description "Wheel download"

    Write-Host "Installing dependencies into isolated portable runtime..." -ForegroundColor Cyan
    $installArgs = @("-m", "pip", "install", "--no-index", "--find-links", $wheelhouse,
        "--no-compile", "--target", $sitePackages) + $targetArgs + @(
        "-r", (Join-Path $appRoot "requirements-portable.txt"),
        ("pip==" + $pipVersion)
    )
    Invoke-Checked -FilePath $buildPython -ArgumentList $installArgs -Description "Cross-install into embedded runtime"

    $portablePython = Join-Path $runtimeRoot "python.exe"
    $prevBytecode = $env:PYTHONDONTWRITEBYTECODE
    $prevSettings = $env:DJANGO_SETTINGS_MODULE
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:DJANGO_SETTINGS_MODULE = "config.settings"
    try {
        Invoke-Checked -FilePath $portablePython -ArgumentList @(
            "-B", (Join-Path $appRoot "manage.py"), "collectstatic", "--noinput", "--clear"
        ) -Description "Django collectstatic"

        Invoke-Checked -FilePath $portablePython -ArgumentList @(
            "-B", (Join-Path $appRoot "docops_server.py"), "self-test"
        ) -Description "Embedded runtime self-test"

        Invoke-Checked -FilePath $portablePython -ArgumentList @(
            "-B", "-m", "pip", "check"
        ) -Description "Portable pip dependency check"
    }
    finally {
        $env:PYTHONDONTWRITEBYTECODE = $prevBytecode
        $env:DJANGO_SETTINGS_MODULE = $prevSettings
    }

    if (-not [string]::IsNullOrWhiteSpace($TesseractDir) -and (Test-Path -LiteralPath (Join-Path $TesseractDir "tesseract.exe") -PathType Leaf)) {
        Write-Host "Bundling optional Apache-2.0 Tesseract OCR runtime..." -ForegroundColor Cyan
        $toolsTess = Join-Path $packageRoot "tools\tesseract"
        New-Item -ItemType Directory -Path $toolsTess -Force | Out-Null
        Get-ChildItem -LiteralPath $TesseractDir -Force | Copy-Item -Destination $toolsTess -Recurse -Force
    }

    Write-Host "Compiling native Windows tray launcher (DocOps.exe)..." -ForegroundColor Cyan
    $launcherExe = Join-Path $packageRoot "DocOps.exe"
    $launcherSource = Join-Path $repositoryRoot "launcher\Program.cs"
    $launcherIcon = Join-Path $repositoryRoot "launcher\DocOps.ico"
    $cscArgs = @(
        "/nologo",
        "/target:winexe",
        "/optimize+",
        "/platform:x64",
        "/out:$launcherExe",
        "/r:System.dll",
        "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll",
        "/r:System.Web.Extensions.dll"
    )
    if (Test-Path -LiteralPath $launcherIcon -PathType Leaf) {
        $cscArgs += "/win32icon:$launcherIcon"
    }
    $cscArgs += $launcherSource
    Invoke-Checked -FilePath $cscPath -ArgumentList $cscArgs -Description "Compile DocOps.exe launcher"

    $prevBytecode = $env:PYTHONDONTWRITEBYTECODE
    $env:PYTHONDONTWRITEBYTECODE = "1"
    try {
        Invoke-WindowsApp -FilePath $launcherExe -ArgumentList @("--self-test") -Description "Compiled launcher self-test"
    }
    finally {
        $env:PYTHONDONTWRITEBYTECODE = $prevBytecode
    }

    $cliBat = @"
@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
"%~dp0runtime\python.exe" -B "%~dp0app\docops_server.py" %*
"@
    [IO.File]::WriteAllText((Join-Path $packageRoot "DocOps-CLI.cmd"), $cliBat, [Text.Encoding]::ASCII)

    $readmePortable = @"
DOCOPS QA PORTABLE - WINDOWS x64 (commit $commit) | ESPAÑOL / ENGLISH
=====================================================================

[ESPAÑOL]
1. Extrae toda la carpeta '$packageName' a una ubicación con permisos de escritura. No ejecutes DocOps.exe desde la vista previa del ZIP.
2. Haz doble clic en DocOps.exe para iniciar el servidor local Waitress y abrir DocOps en una ventana independiente.
   El icono de bandeja te permite gestionar perfiles de PostgreSQL, acceso remoto opcional por Cloudflare Tunnel, idioma y tema, diagnósticos y cierre seguro.
3. No requiere Python, pip, Node, Git ni IDE instalados globalmente.
4. Los datos persistentes (perfiles PostgreSQL cifrados con DPAPI, clave secreta, registros) se guardan fuera de la carpeta de la app.
5. SmartScreen e integridad: DocOps.exe se compila desde el código rastreado en GitHub Actions sin certificado EV comercial, por lo que Windows SmartScreen puede mostrar una advertencia en el primer arranque. Verifica el archivo .sha256 y la atestación de procedencia de GitHub Releases antes de ejecutar.

[ENGLISH]
1. Extract this entire '$packageName' folder to any writable location. Do NOT run DocOps.exe directly from inside the ZIP preview.
2. Double-click DocOps.exe to start the local Waitress server and open DocOps in a standalone app window.
   The system tray icon lets you manage PostgreSQL profiles, opt-in Cloudflare Tunnel remote access, language & theme, diagnostics, and clean shutdown.
3. No global Python, pip, Node, Git, or IDE installation is required.
4. Persistent data (DPAPI-encrypted PostgreSQL profiles, secret key, logs) is stored separately from the app folder so updates preserve your data.
5. SmartScreen & integrity: DocOps.exe is compiled from tracked sources in GitHub Actions without a commercial EV certificate, so Windows SmartScreen may show an 'Unknown publisher' prompt on first run. Verify the .sha256 checksum and GitHub Actions build provenance attestation before running.
"@
    [IO.File]::WriteAllText((Join-Path $packageRoot "README-PORTABLE.txt"), $readmePortable, (New-Object System.Text.UTF8Encoding($true)))

    Get-ChildItem -LiteralPath $packageRoot -Directory -Filter "__pycache__" -Recurse -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

    $maxRelativeLength = 0
    $longestRelative = ""
    $stagePrefixLength = $stage.Length + 1
    Get-ChildItem -LiteralPath $packageRoot -Recurse -File | ForEach-Object {
        $rel = $_.FullName.Substring($stagePrefixLength)
        if ($rel.Length -gt $maxRelativeLength) {
            $maxRelativeLength = $rel.Length
            $longestRelative = $rel
        }
    }
    Write-Host ("Longest relative path in ZIP: {0} chars ({1})" -f $maxRelativeLength, $longestRelative) -ForegroundColor Cyan
    if ($maxRelativeLength -gt 155) {
        throw ("Relative path exceeds Windows Explorer safety limit ({0} > 155): {1}" -f $maxRelativeLength, $longestRelative)
    }

    Write-Host "Creating portable ZIP archive..." -ForegroundColor Cyan
    Compress-Archive -LiteralPath $packageRoot -DestinationPath $stagedZip -CompressionLevel Optimal
    $hash = (Get-FileHash -LiteralPath $stagedZip -Algorithm SHA256).Hash.ToLowerInvariant()
    $stagedChecksum = Join-Path $stage ($packageName + ".zip.sha256")
    [IO.File]::WriteAllText(
        $stagedChecksum,
        ("{0}  {1}{2}" -f $hash, [IO.Path]::GetFileName($zipPath), [Environment]::NewLine),
        [Text.Encoding]::ASCII
    )

    Move-Item -LiteralPath $stagedZip -Destination $zipPath -Force
    Move-Item -LiteralPath $stagedChecksum -Destination $checksumPath -Force

    $metadata = [ordered]@{
        product = "DocOps QA"
        commit = $commit
        built_at_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        embedded_python = $pythonVersion
        zip_file = [IO.Path]::GetFileName($zipPath)
        sha256 = $hash
        size_bytes = (Get-Item -LiteralPath $zipPath).Length
        max_relative_path_length = $maxRelativeLength
    }
    $metadataPath = Join-Path $outputRoot "build-metadata.json"
    [IO.File]::WriteAllText($metadataPath, ($metadata | ConvertTo-Json -Depth 4) + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))

    $sizeMb = [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB, 1)
    Write-Host ""
    Write-Host ("Portable ZIP : {0}" -f $zipPath) -ForegroundColor Green
    Write-Host ("Checksum     : {0}" -f $checksumPath) -ForegroundColor Green
    Write-Host ("Commit       : {0}" -f $commit)
    Write-Host ("CPython      : {0}" -f $pythonVersion)
    Write-Host ("ZIP Size     : {0} MB" -f $sizeMb)
    Write-Host ("SHA-256      : {0}" -f $hash)
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
