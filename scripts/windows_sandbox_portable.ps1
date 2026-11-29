# Guest side of the clean-Windows portable smoke test (Windows PowerShell 5.1, no Python).
# Run by scripts/test_portable_sandbox.py inside Windows Sandbox. Writes result.json,
# the self-test report and a screenshot to the output folder; the host checks them.
param(
  [Parameter(Mandatory = $true)][string]$Zip,
  [Parameter(Mandatory = $true)][string]$Out,
  [switch]$DisableSmartAppControl
)
$ErrorActionPreference = 'Stop'
$Name = 'OpenMenuGDEMUManager'
$result = [ordered]@{ errors = @() }
function Add-Failure([string]$Message) { $script:result.errors += $Message }
$policy = 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy'

try {
  if ($DisableSmartAppControl) {
    Set-ItemProperty -Path $policy -Name VerifiedAndReputablePolicyState -Value 0 -Type DWord
    CiTool.exe --refresh --json | Out-Null
  }
  # 0 = off, 1 = on (enforced), 2 = evaluation.
  $result.smart_app_control = (Get-ItemProperty $policy -ErrorAction SilentlyContinue).VerifiedAndReputablePolicyState
  # A destination with spaces and non-ASCII characters, as in the clean-Windows protocol.
  $install = Join-Path ([Environment]::GetFolderPath('Desktop')) ("OpenMenu prueba " + [char]0x00F1 + [char]0x00E1 + "\$Name")
  $result.install_path_has_non_ascii = $true
  $timer = [Diagnostics.Stopwatch]::StartNew()
  # .NET extraction: the Expand-Archive script module may not load under Smart App Control.
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  New-Item -ItemType Directory -Force (Split-Path -Parent $install) | Out-Null
  [IO.Compression.ZipFile]::ExtractToDirectory($Zip, $install)
  $result.extract_seconds = [math]::Round($timer.Elapsed.TotalSeconds, 1)
  $exe = Join-Path $install "$Name.exe"
  $required = @("$Name.exe", 'README-PORTABLE.txt', 'LICENSE.txt', 'THIRD_PARTY_NOTICES.md',
    '_internal\third_party\buildgdi\buildgdi.exe', '_internal\third_party\openmenu\menu_gdi\disc.gdi',
    '_internal\third_party\openmenu\menu_data\1ST_READ.BIN')
  $missing = @($required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $install $_)) })
  $result.missing_files = $missing
  if ($missing.Count) { Add-Failure "Missing files: $($missing -join ', ')" }
  $result.data_before_start = Test-Path -LiteralPath (Join-Path $install 'data')

  # 1. Built-in startup self-test (no SD scan, no network).
  $selfRoot = 'C:\selftest'
  New-Item -ItemType Directory -Force $selfRoot | Out-Null
  $report = Join-Path $selfRoot 'report.json'
  $self = Start-Process -FilePath $exe -ArgumentList '--self-test', "`"$report`"" -WorkingDirectory $install -PassThru
  if (-not $self.WaitForExit(180000)) { $self.Kill(); Add-Failure 'Self-test did not finish within 180 s.' }
  $result.self_test_exit = $self.ExitCode
  if (Test-Path -LiteralPath $report) {
    Copy-Item -LiteralPath $report -Destination (Join-Path $Out 'self-test-report.json')
    $result.self_test = Get-Content -LiteralPath $report -Raw | ConvertFrom-Json
  } else { Add-Failure 'Self-test wrote no report.' }
  if ($self.ExitCode -ne 0) { Add-Failure "Self-test exit code $($self.ExitCode)." }

  # 2. Normal first start: a window appears and the portable data folder is created next to the exe.
  $data = Join-Path $install 'data'
  if (Test-Path -LiteralPath $data) { Remove-Item -LiteralPath $data -Recurse -Force }
  $app = Start-Process -FilePath $exe -WorkingDirectory $install -PassThru
  $deadline = (Get-Date).AddSeconds(60)
  while ((Get-Date) -lt $deadline -and -not $app.HasExited) {
    $app.Refresh()
    if ($app.MainWindowHandle -ne [IntPtr]::Zero) { break }
    Start-Sleep -Milliseconds 500
  }
  $result.window_shown = (-not $app.HasExited) -and $app.MainWindowHandle -ne [IntPtr]::Zero
  if (-not $result.window_shown) { Add-Failure 'No application window appeared within 60 s.' }
  Start-Sleep -Seconds 5  # let the first-run screen finish painting
  $result.alive_after_start = -not $app.HasExited
  if (-not $result.alive_after_start) { Add-Failure "The application exited during start (code $($app.ExitCode))." }
  try {
    Add-Type -AssemblyName System.Drawing
    Add-Type -Namespace Native -Name Dpi -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);'
    [void][Native.Dpi]::SetProcessDPIAware()
    $width = [Native.Dpi]::GetSystemMetrics(0); $height = [Native.Dpi]::GetSystemMetrics(1)
    $bitmap = New-Object Drawing.Bitmap $width, $height
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $graphics.CopyFromScreen(0, 0, 0, 0, $bitmap.Size)
    $bitmap.Save((Join-Path $Out 'first-start.png'), [Drawing.Imaging.ImageFormat]::Png)
    $graphics.Dispose(); $bitmap.Dispose()
    $result.screen = "${width}x${height}"
  } catch { Add-Failure "Screenshot failed: $($_.Exception.Message)" }
  $result.title = $app.MainWindowTitle
  if (-not $app.HasExited) {
    [void]$app.CloseMainWindow()
    if (-not $app.WaitForExit(15000)) { Stop-Process -Id $app.Id -Force; $result.closed_by = 'kill' } else { $result.closed_by = 'close' }
  }
  $result.data_created = Test-Path -LiteralPath $data
  if (-not $result.data_created) { Add-Failure 'The portable data folder was not created.' }
  if ($result.data_created) {
    $result.data_entries = @(Get-ChildItem -LiteralPath $data -Recurse -Force | ForEach-Object { $_.FullName.Substring($data.Length + 1) })
  }
} catch {
  Add-Failure "Unexpected error: $($_.Exception.Message)"
}
try {
  # Files that Smart App Control / App Control refused to run or load (guest paths only).
  $result.blocked_files = @(Get-WinEvent -LogName 'Microsoft-Windows-CodeIntegrity/Operational' -ErrorAction Stop |
    Where-Object { $_.Id -in 3033, 3077 } | ForEach-Object {
      if ($_.Message -match 'attempted to load (.+?) that') { $Matches[1] -replace '^\\Device\\HarddiskVolume\d+', 'C:' }
    } | Sort-Object -Unique)
} catch { $result.blocked_files = @() }
$result.passed = ($result.errors.Count -eq 0)
$result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Out 'result.json') -Encoding UTF8
