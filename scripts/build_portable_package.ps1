# Builds a self-contained, portable Windows zip package in dist\AntigravityLocal-portable.zip.
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$DistDir = Join-Path $Root "dist"
$StageDir = Join-Path $DistDir "AntigravityLocal-portable"
$ZipPath = Join-Path $DistDir "AntigravityLocal-portable.zip"

if (Test-Path $StageDir) {
    Remove-Item $StageDir -Recurse -Force
}
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}

New-Item -ItemType Directory -Path $StageDir -Force | Out-Null

$RootFiles = @(
    "antigravity_local_start.bat",
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "LICENSE"
)
foreach ($file in $RootFiles) {
    $src = Join-Path $Root $file
    if (Test-Path $src) {
        Copy-Item $src (Join-Path $StageDir $file) -Force
    }
}

$SrcPkg = Join-Path $Root "src\antigravity_local"
$DstPkg = Join-Path $StageDir "src\antigravity_local"
New-Item -ItemType Directory -Path $DstPkg -Force | Out-Null

$ExcludedNames = @(".portable", ".venv", ".env", "secrets.json", "settings.json")
$ExcludedExts = @(".pyc", ".key", ".pem")

Get-ChildItem -Path $SrcPkg -Recurse -File | Where-Object {
    $_.FullName -notmatch "\\__pycache__\\" -and
    $_.FullName -notmatch "\\\.portable\\" -and
    $_.FullName -notmatch "\\\.venv\\" -and
    ($ExcludedNames -notcontains $_.Name) -and
    ($ExcludedExts -notcontains $_.Extension)
} | ForEach-Object {
    $rel = $_.FullName.Substring($SrcPkg.Length).TrimStart("\")
    $target = Join-Path $DstPkg $rel
    $targetParent = Split-Path -Parent $target
    if (-not (Test-Path $targetParent)) {
        New-Item -ItemType Directory -Path $targetParent -Force | Out-Null
    }
    Copy-Item $_.FullName $target -Force
}

# Verify no .portable user data or secret files were staged.
$ForbiddenHits = Get-ChildItem -Path $StageDir -Recurse -Force | Where-Object {
    $_.Name -in @(".portable", ".venv", ".env", "secrets.json", "settings.json") -or
    $_.Extension -in @(".key", ".pem")
}
if ($ForbiddenHits) {
    $paths = ($ForbiddenHits | ForEach-Object { $_.FullName }) -join ", "
    throw "Refusing to package forbidden user-data or secret paths: $paths"
}

Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $ZipPath -Force

$sizeMb = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Portable package created: $ZipPath ($sizeMb MB)"
