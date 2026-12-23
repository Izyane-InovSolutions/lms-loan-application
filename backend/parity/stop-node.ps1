param(
    [Parameter(Mandatory=$true)][int]$NativePid,
    [Parameter(Mandatory=$true)][string]$LauncherPath
)
$ErrorActionPreference = 'Stop'
$taskProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $NativePid"
if (-not $taskProcess) { exit 0 }
$taskLauncher = [System.IO.Path]::GetFullPath($LauncherPath).Replace('\', '/')
$taskCommand = ($taskProcess.CommandLine + '').Replace('\', '/')
if ($taskProcess.Name -ne 'node.exe' -or $taskCommand.IndexOf($taskLauncher, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) {
    # A reboot can recycle a saved PID. Leave an unrelated process alone; stack.sh
    # separately refuses startup if the parity port is occupied.
    Write-Output 'Ignored a stale parity Node PID.'
    exit 0
}
Stop-Process -Id $NativePid -Force
