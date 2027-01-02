[CmdletBinding()]
param(
    [string]$Destination=$PSScriptRoot,
    [string]$Package,
    [string]$Sha256,
    [switch]$Check,
    [switch]$Recover,
    [switch]$Backup,
    [switch]$NoBackup,
    [ValidateSet('yes','no')][string]$SetBackup
)
$ErrorActionPreference='Stop'
function Get-BlockwartLinuxPath([string]$Path) {
    $local=(Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path
    $converted=& wsl.exe -d Ubuntu --exec wslpath -a $local
    if ($LASTEXITCODE -ne 0 -or !("$converted".StartsWith('/'))) { throw 'WSL path conversion failed.' }
    return "$converted".Trim()
}
$params=@('-d','Ubuntu','--exec','/usr/bin/python3','-I',(Get-BlockwartLinuxPath (Join-Path $PSScriptRoot 'updates.py')),'update','--target',(Get-BlockwartLinuxPath $Destination))
if ($Backup) { $params+='--backup' }
if ($NoBackup) { $params+='--no-backup' }
if ($SetBackup) { $params+=@('--set-backup',$SetBackup.ToLowerInvariant()) }
if ($Check) { $params+='--check' }
if ($Recover) { $params+='--recover' }
if ($Package) { $params+=@('--package',(Get-BlockwartLinuxPath $Package)) }
if ($Sha256) { $params+=@('--sha256',$Sha256) }
& wsl.exe @params
if ($LASTEXITCODE -ne 0) { throw 'Blockwart update did not complete. See the preceding diagnostic.' }
