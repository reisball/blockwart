param([switch]$NoBrowser)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$port=39741
$portFile=Join-Path $PSScriptRoot 'Port.txt'
if(Test-Path -LiteralPath $portFile){$port=[int](Get-Content -LiteralPath $portFile -Raw)}
if($port -lt 1024 -or $port -gt 65535){throw 'Invalid port.'}
$addr="http://127.0.0.1:$port/"
function Get-BlockwartLocalStatus {
    try {
        $state=Invoke-RestMethod -Uri ($addr+'api/status') -ContentType 'application/json' -Method Post -Body '{}' -TimeoutSec 2
        if($state.ready -and $null -ne $state.setup){return $state}
    } catch {return $null}
}
$status=Get-BlockwartLocalStatus
if ($status -and !(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'runtime/server.pid'))){throw 'Another catalog already uses this port.'}
if (!$status -and !$NoBrowser -and !(Test-Path -LiteralPath 'runtime') -and !(Test-Path -LiteralPath 'Access.json')) {
    $lang=if ((Get-UICulture).TwoLetterISOLanguageName -eq 'de') {'de'} else {'en'}
    & wsl.exe -d Ubuntu -- python3 access.py --lang $lang
    if($LASTEXITCODE -ne 0){throw 'Setup cancelled. Check WSL Python 3 and the requested network prerequisites.'}
}
if (!$status) {
    $p=Start-Process -FilePath 'wsl.exe' -WorkingDirectory $PSScriptRoot -ArgumentList "-d Ubuntu -- bash run-local.sh" -WindowStyle Hidden -PassThru
    for ($i=0;$i -lt 24;$i++) {
        Start-Sleep -Milliseconds 350
        $status=Get-BlockwartLocalStatus
        if ($status -or $p.HasExited) {break}
    }
}
if (!$status){throw 'Startup failed. Check WSL Ubuntu and runtime/server.log.'}
Write-Output $addr
if (!$NoBrowser) {
    if ($status.setup) {
        Write-Output 'First run. Copy the setup key from the local editor.'
        Start-Process -FilePath 'notepad.exe' -ArgumentList ('"'+(Join-Path $PSScriptRoot 'runtime\setup.key')+'"') -WindowStyle Normal
    }
    Start-Process -FilePath $addr -WindowStyle Normal
}
