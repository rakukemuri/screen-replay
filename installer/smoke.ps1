# Installs the built setup for all users, installs it once more (an update), checks it and uninstalls.
# For the build server only: it changes this Windows
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$setup = (Get-ChildItem (Join-Path $root "dist\ScreenReplay-Setup-*.exe") | Select-Object -First 1).FullName
$app = Join-Path $env:ProgramFiles "Screen Replay"
$exe = Join-Path $app "Screen Replay.exe"
$unins = Join-Path $app "uninstall\unins000.exe"
$run = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

function Start-Checked($file, $arguments) {
    $p = Start-Process -FilePath $file -ArgumentList $arguments -PassThru
    if (-not $p.WaitForExit(300000)) { $p.Kill(); throw "$file did not finish in 5 minutes" }
    if ($p.ExitCode) { throw "$file ended with code $($p.ExitCode)" }
}
function Assert($ok, $text) { if (-not $ok) { throw "FAILED: $text" }; Write-Host "ok: $text" }
function UsersMayWrite($path) {
    $sid = New-Object System.Security.Principal.SecurityIdentifier "S-1-5-32-545"
    $rules = (Get-Acl -LiteralPath $path).GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])
    [bool]($rules | Where-Object { $_.IdentityReference -eq $sid -and ($_.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::WriteData) })
}

foreach ($pass in "install", "update") {
    Start-Checked $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS /TASKS="autostart"'
    Assert (Test-Path $exe) "${pass}: the program is in Program Files"
    Assert (Test-Path $unins) "${pass}: the uninstaller has its own folder"
    Assert (UsersMayWrite $app) "${pass}: users may write to the program folder"
    foreach ($p in $exe, (Join-Path $app "_internal"), (Join-Path $app "uninstall"), $unins) {
        Assert (-not (UsersMayWrite $p)) "${pass}: users may not change $p"
    }
}
Assert ((Get-ItemProperty $run)."Screen Replay" -like "*$exe*--tray*") "the start with Windows is switched on"
Start-Checked $unins "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART"
for ($i = 0; $i -lt 60 -and (Test-Path $exe); $i++) { Start-Sleep 1 }  # the uninstaller goes on from a copy in TEMP
Assert (-not (Test-Path $exe)) "the program is removed"
Assert (-not (Get-ItemProperty $run)."Screen Replay") "the start with Windows is removed"
