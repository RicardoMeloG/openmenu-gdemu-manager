param(
  [string]$Version = "dev",
  [switch]$Integration,
  # Python that runs pytest and PyInstaller. Defaults to the `py` launcher's.
  [string]$PythonExecutable = "",
  # Skip pytest when a previous step (for example the CI tests job) already ran it.
  [switch]$SkipTests,
  [switch]$SkipDependencyInstall,
  # Reports from the executable checks. Defaults to dist\release-evidence-<Version>.
  [string]$EvidenceDir = "",
  [int]$ExeTimeoutSeconds = 600
)

$ErrorActionPreference = "Stop"
if ($PSVersionTable.PSVersion.Major -ge 7) {
  $PSNativeCommandUseErrorActionPreference = $true
}

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $PythonExecutable) {
  $PythonExecutable = (py -c "import sys; print(sys.executable)").Trim()
}

if (-not $SkipTests) {
  $previousPlatform = $env:QT_QPA_PLATFORM
  $env:QT_QPA_PLATFORM = "offscreen"
  try {
    & $PythonExecutable -m pytest
    if ($LASTEXITCODE -ne 0) { throw "pytest failed with exit code $LASTEXITCODE." }
    if ($Integration) {
      $env:OPENMENU_RUN_INTEGRATION = "1"
      & $PythonExecutable -m pytest -m integration
      if ($LASTEXITCODE -ne 0) { throw "Integration tests failed with exit code $LASTEXITCODE." }
    }
  }
  finally {
    Remove-Item Env:\OPENMENU_RUN_INTEGRATION -ErrorAction SilentlyContinue
    if ($null -eq $previousPlatform) { Remove-Item Env:\QT_QPA_PLATFORM -ErrorAction SilentlyContinue }
    else { $env:QT_QPA_PLATFORM = $previousPlatform }
  }
}

.\scripts\build_portable.ps1 -Version $Version -PythonExecutable $PythonExecutable -SkipDependencyInstall:$SkipDependencyInstall

$Name = "OpenMenuGDEMUManager"
$DistRoot = Join-Path $Root "dist"
$PortableRoot = Join-Path $DistRoot "$Name-Portable"
$ZipPath = Join-Path $DistRoot "$Name-$Version-portable-windows.zip"
$ChecksumPath = "$ZipPath.sha256.txt"
if (-not $EvidenceDir) {
  $EvidenceDir = Join-Path $DistRoot "release-evidence-$Version"
}
if (-not [IO.Path]::IsPathRooted($EvidenceDir)) {
  $EvidenceDir = Join-Path $Root $EvidenceDir
}
$EvidenceDir = [IO.Path]::GetFullPath($EvidenceDir)

$requiredEntries = @(
  "$Name.exe",
  "README-PORTABLE.txt",
  "LICENSE.txt",
  "THIRD_PARTY_NOTICES.md",
  "_internal/third_party/buildgdi/buildgdi.exe",
  "_internal/third_party/buildgdi/LICENSE-DiscUtilsGD.txt",
  "_internal/third_party/buildgdi/SHA256SUMS.txt",
  "_internal/third_party/openmenu/IP.BIN",
  "_internal/third_party/openmenu/menu_gdi/disc.gdi",
  "_internal/third_party/openmenu/menu_gdi/track01.iso",
  "_internal/third_party/openmenu/menu_data/1ST_READ.BIN",
  "_internal/third_party/openmenu/LICENSE-GDMENUCardManager.txt"
)

foreach ($path in @($ZipPath, $ChecksumPath) + @($requiredEntries | ForEach-Object { Join-Path $PortableRoot $_ })) {
  if (-not (Test-Path -LiteralPath $path)) {
    throw "Missing release artifact: $path"
  }
}

# The checksum file must describe this exact ZIP.
$expectedHash = ((Get-Content -LiteralPath $ChecksumPath -Raw).Trim() -split '\s+')[0]
$actualHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash
if ($expectedHash -ne $actualHash) {
  throw "Checksum file does not match the ZIP ($expectedHash vs $actualHash)."
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
  $entries = @($zip.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
  foreach ($entry in $requiredEntries) {
    if ($entries -notcontains $entry) {
      throw "ZIP is missing required entry: $entry"
    }
  }
  if ($entries -contains "Run-Portable.cmd") {
    throw "ZIP must not include Run-Portable.cmd. Users should launch $Name.exe directly."
  }
  foreach ($forbidden in @("data/", "local-artifacts/")) {
    if ($entries | Where-Object { $_.StartsWith($forbidden, [StringComparison]::OrdinalIgnoreCase) }) {
      throw "ZIP must not include $forbidden"
    }
  }
}
finally {
  $zip.Dispose()
}

# Every executable check below runs on a fresh extraction of the ZIP, the file
# that is published, not on the dist folder it was made from.
if (Test-Path -LiteralPath $EvidenceDir) {
  $resolvedDist = [IO.Path]::GetFullPath($DistRoot) + [IO.Path]::DirectorySeparatorChar
  if (-not $EvidenceDir.StartsWith($resolvedDist, [StringComparison]::OrdinalIgnoreCase) -and (Get-ChildItem -LiteralPath $EvidenceDir -Force | Select-Object -First 1)) {
    throw "Evidence folder outside dist must be empty: $EvidenceDir"
  }
  Remove-Item -LiteralPath $EvidenceDir -Recurse -Force
}
$null = New-Item -ItemType Directory -Path $EvidenceDir
$Extracted = Join-Path $EvidenceDir "extracted"
[IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $Extracted)
$exe = Join-Path $Extracted "$Name.exe"

function Invoke-ReleaseExe([string[]]$Arguments, [string]$What) {
  $quoted = @($Arguments | ForEach-Object { '"' + $_ + '"' })
  $process = Start-Process -FilePath $exe -ArgumentList $quoted -WorkingDirectory $Extracted -PassThru
  if (-not $process.WaitForExit($ExeTimeoutSeconds * 1000)) {
    Stop-Process -Id $process.Id -Force
    throw "$What did not finish within $ExeTimeoutSeconds s."
  }
  return $process.ExitCode
}

# 1. Normal start on the fresh extraction: the window stays open and creates
#    the portable data folder next to the executable.
$data = Join-Path $Extracted "data"
$process = Start-Process -FilePath $exe -WorkingDirectory $Extracted -PassThru
Start-Sleep -Seconds 5
$started = -not $process.HasExited
if ($started) {
  $null = $process.CloseMainWindow()
  Start-Sleep -Seconds 2
  if (-not $process.HasExited) {
    Stop-Process -Id $process.Id -Force
  }
}
if (-not $started) {
  throw "$Name.exe exited during smoke test with code $($process.ExitCode)."
}
if (-not (Test-Path -LiteralPath $data)) {
  throw "$Name.exe did not create portable data folder."
}

# 2. Startup self-test: V2 window and icons, no SD scan, no network.
$selfTestReport = Join-Path $EvidenceDir "self-test-report.json"
$code = Invoke-ReleaseExe @("--self-test", $selfTestReport) "Self-test"
if (-not (Test-Path -LiteralPath $selfTestReport)) { throw "Self-test wrote no report (exit $code)." }
$selfTest = Get-Content -LiteralPath $selfTestReport -Raw | ConvertFrom-Json
if ($code -ne 0 -or -not $selfTest.startup -or -not $selfTest.icons -or @($selfTest.errors).Count -gt 0) {
  throw "Self-test failed (exit $code): $(Get-Content -LiteralPath $selfTestReport -Raw)"
}
Write-Host "Self-test passed: version $($selfTest.version)."

# A release label must match the version the executable reports.
if ($Version -match '^\d+\.\d+\.\d+(-beta\.\d+)?$' -and $selfTest.version -ne $Version) {
  throw "Executable reports version $($selfTest.version), expected $Version. Update pyproject.toml and _metadata.py before tagging."
}

# 3. Flow test: setup, GDI/CDI import, cover, save, openMenu/DAT rebuild and
#    GDEMU.ini preservation on synthetic discs in a temporary stand-in SD.
$flowWork = Join-Path $EvidenceDir "flow-test"
$code = Invoke-ReleaseExe @("--flow-test", $flowWork) "Flow test"
$flowReport = Join-Path $flowWork "flow-test-report.json"
if (-not (Test-Path -LiteralPath $flowReport)) { throw "Flow test wrote no report (exit $code)." }
$flow = Get-Content -LiteralPath $flowReport -Raw | ConvertFrom-Json
foreach ($step in $flow.steps) {
  Write-Host ("  {0} {1} ({2} s) {3}" -f $(if ($step.ok) { "PASS" } else { "FAIL" }), $step.name, $step.seconds, $step.detail)
}
if ($code -ne 0 -or -not $flow.passed -or -not $flow.frozen -or $flow.network_requested) {
  throw "Flow test failed (exit $code); see $flowReport"
}
Copy-Item -LiteralPath $flowReport -Destination (Join-Path $EvidenceDir "flow-test-report.json")
Write-Host "Flow test passed on the $($flow.qt_platform) Qt platform in $($flow.seconds) s."

Write-Host "Release validation passed."
Write-Host (Get-Content $ChecksumPath)
