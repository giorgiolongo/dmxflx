param(
    [switch]$Autostart,
    [switch]$Desktop,
    [switch]$Launch,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$pyArgs = @("-m", "dmxflx.install")
if ($Autostart) { $pyArgs += "--autostart" }
if ($Desktop)   { $pyArgs += "--desktop" }
if ($Launch)    { $pyArgs += "--launch" }
if ($Uninstall) { $pyArgs += "--uninstall" }

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py @pyArgs
} else {
    & python @pyArgs
}
