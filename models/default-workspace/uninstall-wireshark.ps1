#requires -Version 5.1
# Uninstall Wireshark 1.4.3 and remove leftovers.
# ASCII-only on purpose: the install path contains non-ASCII characters and is
# resolved at runtime from the registry, so this file's encoding never matters.

$ErrorActionPreference = 'Stop'

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
    Write-Host '[ERROR] Administrator rights required.' -ForegroundColor Red
    Write-Host '        Right-click the .cmd file and choose "Run as administrator".'
    exit 1
}

# --- locate the installation from the registry ------------------------------
$key = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Wireshark'
$exe = $null
if (Test-Path $key) {
    $raw = (Get-ItemProperty $key -ErrorAction SilentlyContinue).UninstallString
    if ($raw) { $exe = $raw.Trim().Trim('"') }
}

if (-not $exe -or -not (Test-Path -LiteralPath $exe)) {
    Write-Host '[ERROR] Wireshark uninstaller not found (already removed?).' -ForegroundColor Red
    exit 2
}

$dir = Split-Path -Parent $exe

# --- show the plan ----------------------------------------------------------
$sum = (Get-ChildItem -LiteralPath $dir -Recurse -File -ErrorAction SilentlyContinue |
        Measure-Object -Property Length -Sum)
$mb = 0.0
if ($sum -and $sum.Sum) { $mb = $sum.Sum / 1MB }

Write-Host ''
Write-Host '  Install folder : ' -NoNewline; Write-Host $dir -ForegroundColor Yellow
Write-Host ('  Folder size    : {0:N1} MB / {1} files' -f $mb, $sum.Count)
Write-Host ''
Write-Host '  Steps:'
Write-Host '    1. close wireshark / dumpcap / tshark'
Write-Host '    2. run the official uninstaller silently'
Write-Host '    3. delete the leftover folder'
Write-Host '    4. remove Start Menu shortcut + registry entry'
Write-Host '  Note: WinPcap 4.1.2 is a SEPARATE program and is not removed here.'
Write-Host ''
$answer = Read-Host '  Continue? [Y/N]'
if ($answer -notmatch '^(y|yes|Y|YES)$') {
    Write-Host '  Cancelled. Nothing was changed.'
    exit 0
}

# --- 1. stop running components --------------------------------------------
Write-Host ''
Write-Host '[1/4] Stopping running processes...'
foreach ($name in @('wireshark', 'dumpcap', 'tshark', 'rawshark', 'editcap', 'capinfos')) {
    Get-Process -Name $name -ErrorAction SilentlyContinue |
        Stop-Process -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 800

# --- 2. run the vendor uninstaller -----------------------------------------
Write-Host '[2/4] Running uninstaller (silent)...'
try {
    Start-Process -FilePath $exe -ArgumentList '/S' -WorkingDirectory $dir -ErrorAction Stop | Out-Null
} catch {
    Write-Host ('      Could not start uninstaller: {0}' -f $_.Exception.Message) -ForegroundColor Yellow
}

$deadline = (Get-Date).AddSeconds(120)
while ((Test-Path -LiteralPath $dir) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 500
}

# --- 3. remove whatever is left --------------------------------------------
if (Test-Path -LiteralPath $dir) {
    Write-Host '[3/4] Removing leftover folder...'
    for ($i = 1; $i -le 5; $i++) {
        try {
            Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction Stop
            break
        } catch {
            Start-Sleep -Seconds 3
        }
    }
    if (Test-Path -LiteralPath $dir) {
        Write-Host '      [WARN] Folder still present (file in use). Reboot, then delete it.' -ForegroundColor Yellow
    } else {
        Write-Host '      Folder deleted.'
    }
} else {
    Write-Host '[3/4] Folder already gone.'
}

# --- 4. shortcut + registry -------------------------------------------------
Write-Host '[4/4] Cleaning shortcut and registry...'
$lnk = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\Wireshark.lnk'
if (Test-Path -LiteralPath $lnk) {
    Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue
    Write-Host '      Start Menu shortcut removed.'
}
foreach ($k in @($key, 'HKLM:\SOFTWARE\WOW6432Node\Wireshark')) {
    if (Test-Path $k) {
        Remove-Item $k -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host ('      Registry key removed: {0}' -f $k)
    }
}

# --- verify -----------------------------------------------------------------
Write-Host ''
$leftDir = Test-Path -LiteralPath $dir
$leftReg = Test-Path $key
if (-not $leftDir -and -not $leftReg) {
    Write-Host '  DONE - Wireshark 1.4.3 has been uninstalled.' -ForegroundColor Green
} else {
    Write-Host '  PARTIAL - leftovers remain:' -ForegroundColor Yellow
    if ($leftDir) { Write-Host ('    folder: {0}' -f $dir) }
    if ($leftReg) { Write-Host '    registry: Uninstall\Wireshark' }
    Write-Host '  Reboot and re-run this script, or delete them manually.'
}
Write-Host ''
Write-Host '  Optional: user preferences live in %APPDATA%\Wireshark (keep or delete yourself).'
Write-Host '  Separate:  WinPcap 4.1.2 -> "C:\Program Files (x86)\WinPcap\uninstall.exe"'
