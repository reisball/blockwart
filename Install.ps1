[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Destination,
    [ValidateRange(1024,65535)][int]$Port=39741,
    [switch]$Check,
    [switch]$LocalOnly,
    [ValidateSet("en","de")][string]$Lang="en",
    [switch]$Start
)
$ErrorActionPreference='Stop'
if ($Destination -notmatch '^[A-Za-z]:[\\/]') { throw 'Specify an absolute local Windows path.' }
$localPath=[IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $localPath) { throw 'Destination exists. Select a new folder. Existing files are preserved.' }
$parent=[IO.Path]::GetDirectoryName($localPath)
if (!(Test-Path -LiteralPath $parent -PathType Container)) {throw 'Parent directory missing.'}
$files=@('blockwart','updates.py','VERSION','Update.ps1','LICENSE','Start.cmd','Start.ps1','Stop.cmd','access.py','run-local.sh','stop-local.sh','mcp.py','openclaw_setup.py','blockwart_memory.py','skills/blockwart/SKILL.md','dist/SKILL.md','Agent-Start.md','Agent-Start.de.md','Agenten.md','README.md','README.de.md','SECURITY.md','CONTRIBUTING.md','web/plattenblick.svg','docs/inventory.png','Pilot.md','MCP-Pruefung.md','Pruefung.md','tools.json','Install.ps1','agentcheck.py','bin/blockwart-mcp','dist/plattenblick.svg','dist/index.html','dist/app.js','dist/app.css','dist/example.json','examples/beispiel.json','examples/betrieb.json','examples/kontext.json','examples/netz.json','examples/compute.json','examples/interfaces.json')
$files += @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'docs') -Filter '*.md' -File | ForEach-Object { 'docs/' + $_.Name })
$checks=@{}
foreach($file in $files){
    $path=Join-Path $PSScriptRoot $file
    if (!(Test-Path -LiteralPath $path -PathType Leaf)) { throw "Package file missing - $file" }
    $checks[$file]=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
}
$arch=& wsl.exe -d Ubuntu -- uname -m
if ($LASTEXITCODE -ne 0 -or "$arch".Trim() -ne 'x86_64') { throw 'WSL Ubuntu x86_64 is required.' }
$listener=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$Port)
try { $listener.ExclusiveAddressUse=$true; $listener.Start() }
catch { throw "Port $Port unavailable. $($_.Exception.Message)" }
finally { $listener.Stop() }
Write-Output "WSL Ubuntu x86_64 / $localPath / http://127.0.0.1:$Port/"
if ($Check) {Write-Output 'Check only. No folder created.';return}
New-Item -ItemType Directory -Path $localPath -ErrorAction Stop | Out-Null
foreach($part in @('dist','bin','examples','docs','web','skills/blockwart')){[IO.Directory]::CreateDirectory((Join-Path $localPath $part))|Out-Null}
foreach ($file in $files){
    $out=Join-Path $localPath $file
    [IO.File]::Copy((Join-Path $PSScriptRoot $file),$out,$false)
    if ((Get-FileHash -LiteralPath $out -Algorithm SHA256).Hash -ne $checks[$file]) {throw "Copy failed for $file"}
}
[IO.File]::WriteAllText((Join-Path $localPath 'Port.txt'),"$Port",[Text.Encoding]::ASCII)
Write-Output 'Local copy verified. Accounts, runtime data and secrets excluded.'
if(!$LocalOnly -and ![Console]::IsInputRedirected){
    Push-Location -LiteralPath $localPath
    try {
        & wsl.exe -d Ubuntu -- python3 access.py --lang $Lang
        if($LASTEXITCODE -ne 0){throw 'Setup cancelled. Check WSL Python 3 and the requested network prerequisites.'}
    } finally {Pop-Location}
}
[IO.Directory]::CreateDirectory((Join-Path $localPath 'runtime')) | Out-Null
if($Start){ Push-Location; try { & (Join-Path $localPath 'Start.ps1') -NoBrowser } finally { Pop-Location } }
