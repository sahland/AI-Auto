[CmdletBinding()]
param(
    [ValidateSet('codex', 'antigravity')]
    [string]$Runtime = 'codex'
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem) {
    '{"schema_version":1,"status":"FAILED","prerequisite_error":"Native Windows x64 required","inference_performed":false}'
    exit 1
}
try {
    $launcher = (Get-Command py.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $currentShell = (Get-Process -Id $PID -ErrorAction Stop).Path
} catch {
    '{"schema_version":1,"status":"FAILED","prerequisite_error":"Python launcher or PowerShell unavailable","inference_performed":false}'
    exit 1
}
Push-Location -LiteralPath $PSScriptRoot
try {
    $result = & $launcher -3 -X utf8 -B -m experiments.windows_qualification --powershell-executable $currentShell --runtime $Runtime
    $code = $LASTEXITCODE
    if ($result) {
        $result
    } else {
        '{"schema_version":1,"status":"FAILED","prerequisite_error":"Python qualification could not start","inference_performed":false}'
        $code = 1
    }
} finally {
    Pop-Location
}
exit $code
