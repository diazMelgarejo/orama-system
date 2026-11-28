#Requires -Version 5.1

<#
.SYNOPSIS
    start.ps1 — orama-system Windows counterpart to start.sh  v1.1.0.0

.DESCRIPTION
    Starts the orama services on a Windows host that runs LM Studio as the GPU
    backend: Perpetua-Tools (PT), the orama API and the Portal dashboard, plus a
    fourth service, the Portal TLS front end, when PORTAL_TLS_ENABLED is on.
    This script is the Windows-native equivalent of start.sh and covers the CLI
    modes that start.sh exposes. Flags are read from the raw arguments, so use the
    --kebab-case form shown here (the -PascalCase aliases also work):

      .\start.ps1             — start all services, open browser
      .\start.ps1 --no-open   — start all, skip browser
      .\start.ps1 --stop      — stop the services (PT, orama, Portal, Portal TLS)
                               and the LM Link watcher, using the PID files
      .\start.ps1 --status    — show port-listener status
      .\start.ps1 --list      — show resolved read-only configuration
                               (add --include-network to reveal non-loopback hosts)
      .\start.ps1 --validate  — validate launcher argument handling without setup
      .\start.ps1 --fleet-status[=text|json] — show fleet topology and exit
      .\start.ps1 --discover  — re-run LAN path discovery, rewrite .paths.ps1, exit
      .\start.ps1 --hardware-policy — validate model↔hardware affinity and exit
      .\start.ps1 --lan-peer    — start every service, including the Portal TLS
                               front end, then run the peer probe. Peers can
                               reach this host only after that front end is up.
      .\start.ps1 --restart-portal — restart only the Portal and its TLS proxy;
                               PT and orama keep running
      .\start.ps1 --help      — print the option summary

.NOTES
    Windows-only requirements live in this /windows folder.
    The main logic mirrors start.sh line-by-line so both files stay in sync.

    Ports:
      8000  Perpetua-Tools  (PT  — Layer 2)
      8001  orama API       (US  — Layer 3 reasoning engine)
      8002  Portal dashboard
      8443  Portal TLS front end (--lan-peer turns it on unless
            PORTAL_TLS_ENABLED is 0/false/no/off; PORTAL_TLS_PORT)

    Service processes are launched detached (scripts\lib\spawn_detached.py), so
    they keep running after this script exits. stdout/stderr are appended to
    .logs\<svc>.log and the PID to .logs\<svc>.pid in the repo root.

    UTF-8 fix (PowerShell defaults to system ANSI codepage on Win):
      [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
      $env:PYTHONIOENCODING = 'utf-8'
    Both are applied automatically below.
#>

#Requires -Version 5.1
# All CLI flags parsed from $args for start.sh parity (--no-open, --stop, etc.).
# PowerShell switch params do not accept --kebab-case; $PID is read-only — avoid $pid.
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$NoOpen = $false
$Stop = $false
$Status = $false
$FleetStatus = $false
$FleetStatusFormat = 'text'
$Discover = $false
$HardwarePolicy = $false
$LanPeer = $false
$RestartPortal = $false
$ValidateOnly = $false
$ListOnly = $false
$ListIncludeNetwork = $false

function Show-Usage {
    <#
    .SYNOPSIS
    Print the launcher option summary (--help) to the host.
    #>
    @"
Usage: .\platform\windows\start.ps1 [options]

Options:
  --no-open              Start services without opening the Portal browser.
  --stop                 Stop PT, orama, and Portal services.
  --status               Show service status and hardware policy.
  --list                 Show resolved configuration without setup or probes.
  --include-network      Reveal non-loopback hosts in --list output.
  --fleet-status[=text]  Show current fleet topology and exit.
  --fleet-status=json    Show current fleet topology as JSON and exit.
  --discover             Re-run LAN path discovery, rewrite .paths.ps1, and exit.
  --hardware-policy      Validate model/hardware affinity and exit.
  --validate             Validate launcher arguments without environment, bootstrap,
                         discovery, or service startup.
  --lan-peer             LAN-bind services and probe the peer after startup.
  --restart-portal       Restart only Portal and its TLS proxy; PT and orama keep running.
  --help, -h             Show this help.
"@ | Write-Host
}

function Get-ListPathsValue {
    <#
    .SYNOPSIS
    Read one quoted variable assignment from .paths.ps1 without executing the file.
    .PARAMETER PathsFile
    Path to .paths.ps1.
    .PARAMETER VariableName
    Variable name to look up, without the dollar sign.
    .OUTPUTS
    The quoted value, or null when the file or the assignment is absent.
    #>
    param([string]$PathsFile, [string]$VariableName)
    if (-not (Test-Path $PathsFile)) { return $null }
    $pattern = '^\s*\${0}\s*=\s*[''"](?<value>.*?)[''"]\s*$' -f [regex]::Escape($VariableName)
    foreach ($line in Get-Content -LiteralPath $PathsFile) {
        if ($line -match $pattern) { return $Matches['value'] }
    }
    return $null
}

function Get-ListConfigValue {
    <#
    .SYNOPSIS
    Resolve a --list setting from .paths.ps1, then the process environment, then a default.
    .OUTPUTS
    A hashtable with Value and Source (.paths.ps1, environment:NAME, or default).
    #>
    param([string]$PathsFile, [string]$PathsVariable, [string[]]$EnvironmentNames, [string]$DefaultValue)
    $fromPaths = Get-ListPathsValue -PathsFile $PathsFile -VariableName $PathsVariable
    if ($fromPaths) { return @{ Value = $fromPaths; Source = '.paths.ps1' } }
    foreach ($name in $EnvironmentNames) {
        $value = [Environment]::GetEnvironmentVariable($name, 'Process')
        if ($value) { return @{ Value = $value; Source = "environment:$name" } }
    }
    return @{ Value = $DefaultValue; Source = 'default' }
}

function Get-ListResolvedHost {
    <#
    .SYNOPSIS
    Resolve the bind host shown by --list from the LAN switch and host variables, without side effects.
    .OUTPUTS
    The wildcard address when the LAN switch is truthy, else the first non-empty host variable, else the default.
    #>
    param([string]$LanEnvironment, [string[]]$HostEnvironments, [string]$DefaultHost)
    $lan = [Environment]::GetEnvironmentVariable($LanEnvironment, 'Process')
    if ($lan -and $lan.Trim().ToLower() -in @('1', 'true', 'yes')) { return '0.0.0.0' }
    foreach ($name in $HostEnvironments) {
        $hostValue = [Environment]::GetEnvironmentVariable($name, 'Process')
        if ($hostValue -and $hostValue.Trim()) { return $hostValue.Trim() }
    }
    return $DefaultHost
}

function Get-ListEnvironmentOrDefault {
    <#
    .SYNOPSIS
    Return a process environment variable for --list, or the default when it is unset or empty.
    #>
    param([string]$Name, [string]$DefaultValue)
    $value = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ($value) { return $value }
    return $DefaultValue
}

function Format-ListHost {
    <#
    .SYNOPSIS
    Format a resolved host for --list output, redacting non-loopback hosts unless network details were requested.
    .PARAMETER IncludeNetwork
    True when --include-network was passed.
    #>
    param([string]$ResolvedHost, [bool]$IncludeNetwork)
    if ($ResolvedHost -in @('localhost', '127.0.0.1', '::1')) { return "$ResolvedHost (loopback)" }
    if ($ResolvedHost -eq '0.0.0.0' -and $IncludeNetwork) { return '0.0.0.0 (all interfaces)' }
    if ($IncludeNetwork) { return $ResolvedHost }
    return '<redacted; pass --include-network>'
}

function Show-ReadOnlyConfiguration {
    <#
    .SYNOPSIS
    Print the resolved launcher configuration (--list) without loading environment, bootstrapping, probing or starting anything.
    .PARAMETER IncludeNetwork
    Reveal non-loopback hosts instead of redacting them.
    #>
    param([bool]$IncludeNetwork)
    $scriptDir = Split-Path -Parent $PSCommandPath
    $repoRoot = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
    $pathsFile = Join-Path $repoRoot '.paths.ps1'
    $ptDir = Get-ListConfigValue -PathsFile $pathsFile -PathsVariable 'PtDir' -EnvironmentNames @('PERPETUA_TOOLS_PATH', 'PT_HOME', 'PERPETUA_TOOLS_ROOT', 'PERPETUATOOLSROOT') -DefaultValue '<unresolved>'
    $ptPython = Get-ListConfigValue -PathsFile $pathsFile -PathsVariable 'PtPython' -EnvironmentNames @('PT_PYTHON') -DefaultValue '<unresolved>'
    $usPython = Get-ListConfigValue -PathsFile $pathsFile -PathsVariable 'UsPython' -EnvironmentNames @('US_PYTHON') -DefaultValue '<unresolved>'
    $ptPort = Get-ListEnvironmentOrDefault -Name 'PT_PORT' -DefaultValue '8000'
    $usPort = Get-ListEnvironmentOrDefault -Name 'US_PORT' -DefaultValue '8001'
    $portalPort = Get-ListEnvironmentOrDefault -Name 'PORTAL_PORT' -DefaultValue '8002'
    $ptHost = Get-ListResolvedHost -LanEnvironment 'PT_BIND_LAN' -HostEnvironments @('PT_HOST') -DefaultHost '127.0.0.1'
    $usHost = Get-ListResolvedHost -LanEnvironment 'ORAMA_BIND_LAN' -HostEnvironments @('ORAMASYS_HOST') -DefaultHost '127.0.0.1'
    $portalHost = Get-ListResolvedHost -LanEnvironment 'PORTAL_BIND_LAN' -HostEnvironments @('PORTAL_HOST') -DefaultHost '127.0.0.1'
    $token = [Environment]::GetEnvironmentVariable('ORAMA_CONTROL_PLANE_TOKEN', 'Process')

    Write-Host 'Launcher configuration (read-only; no environment loading, bootstrap, discovery, probes, or services)'
    Write-Host ("  {0,-20} {1}" -f 'SCRIPT_DIR', $scriptDir)
    Write-Host ("  {0,-20} {1}" -f 'PATHS_FILE', $(if (Test-Path $pathsFile) { 'present' } else { 'absent' }))
    Write-Host ("  {0,-20} {1} ({2})" -f 'PT_DIR', $ptDir.Value, $ptDir.Source)
    Write-Host ("  {0,-20} {1} ({2})" -f 'PT_PYTHON', $ptPython.Value, $ptPython.Source)
    Write-Host ("  {0,-20} {1} ({2})" -f 'US_PYTHON', $usPython.Value, $usPython.Source)
    Write-Host ("  {0,-20} {1}" -f 'PT_PORT', $ptPort)
    Write-Host ("  {0,-20} {1}" -f 'US_PORT', $usPort)
    Write-Host ("  {0,-20} {1}" -f 'PORTAL_PORT', $portalPort)
    Write-Host ("  {0,-20} {1}" -f 'PT_HOST', (Format-ListHost -ResolvedHost $ptHost -IncludeNetwork $IncludeNetwork))
    Write-Host ("  {0,-20} {1}" -f 'US_HOST', (Format-ListHost -ResolvedHost $usHost -IncludeNetwork $IncludeNetwork))
    Write-Host ("  {0,-20} {1}" -f 'PORTAL_HOST', (Format-ListHost -ResolvedHost $portalHost -IncludeNetwork $IncludeNetwork))
    Write-Host ("  {0,-20} {1}" -f 'CONTROL_PLANE_TOKEN', $(if ($token) { 'configured' } else { 'not configured' }))
}

foreach ($a in $args) {
    switch -Regex ($a) {
        '^--no-open$|^-NoOpen$'        { $NoOpen = $true }
        '^--stop$|^-Stop$'             { $Stop = $true }
        '^--status$|^-Status$'         { $Status = $true }
        '^--list$|^-List$'             { $ListOnly = $true }
        '^--include-network$'          { $ListIncludeNetwork = $true }
        '^--fleet-status$|^-FleetStatus$' { $FleetStatus = $true; $FleetStatusFormat = 'text' }
        '^--fleet-status=json$|^-FleetStatus=json$' { $FleetStatus = $true; $FleetStatusFormat = 'json' }
        '^--fleet-status=text$|^-FleetStatus=text$' { $FleetStatus = $true; $FleetStatusFormat = 'text' }
        '^--discover$|^-Discover$'     { $Discover = $true }
        '^--hardware-policy$|^-HardwarePolicy$' { $HardwarePolicy = $true }
        '^--validate$|^-Validate$'     { $ValidateOnly = $true }
        '^--lan-peer$|^-LanPeer$'      { $LanPeer = $true }
        '^--restart-portal$|^-RestartPortal$' { $RestartPortal = $true }
        '^--help$|^-h$|^-Help$'        { Show-Usage; exit 0 }
        default { throw "Unknown argument: $a. Supported: --no-open --stop --status --fleet-status[=text|json] --discover --hardware-policy --validate --lan-peer --help" }
    }
}

if ($ListIncludeNetwork -and -not $ListOnly) {
    throw '--include-network is only valid with --list.'
}
if ($ListOnly -and ($NoOpen -or $Stop -or $Status -or $FleetStatus -or $Discover -or $HardwarePolicy -or $LanPeer -or $RestartPortal)) {
    throw '--list cannot be combined with lifecycle or probe modes.'
}
if ($ValidateOnly -and ($ListOnly -or $ListIncludeNetwork -or $NoOpen -or $Stop -or $Status -or $FleetStatus -or $Discover -or $HardwarePolicy -or $LanPeer -or $RestartPortal)) {
    throw '--validate cannot be combined with another launcher mode.'
}
if ($RestartPortal -and ($Stop -or $Status -or $FleetStatus -or $Discover -or $HardwarePolicy -or $LanPeer)) {
    throw '--restart-portal cannot be combined with another lifecycle or probe mode.'
}

if ($ValidateOnly) {
    Write-Host 'Launcher validation passed: arguments parsed; no environment, bootstrap, discovery, or services started.'
    exit 0
}

if ($ListOnly) {
    Show-ReadOnlyConfiguration -IncludeNetwork $ListIncludeNetwork
    exit 0
}

# F23: modes that must never install, repair venvs, or write secrets/tokens.
# --discover is deliberately NOT here: it must (re)write .paths.ps1.
$ReadOnlyMode = [bool]($Stop -or $Status -or $FleetStatus -or $HardwarePolicy)

# ── UTF-8 everywhere ──────────────────────────────────────────────────────────
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8       = '1'

# ── Paths ─────────────────────────────────────────────────────────────────────
$ScriptDir  = Split-Path -Parent $PSCommandPath
$RepoRoot   = (Resolve-Path (Join-Path $ScriptDir '..\..')).Path
$LogDir     = Join-Path $RepoRoot '.logs'
$PathsFile  = Join-Path $RepoRoot '.paths.ps1'

# ── Latest main + job-object escape (service-start modes on Windows) ─────────
# An agent or desktop-app shell can sit inside a Windows job object that denies
# breakaway. spawn_detached then launches every service inside that job, and the
# whole stack (PT, orama, Portal, TLS front end) dies when that app restarts.
# Before anything is installed or started, this launcher:
#   1. moves clean, detached run checkouts that trail origin/main to origin/main
#      (branch checkouts and local or PR commits are left alone), and
#   2. relaunches itself outside the job through WMI Win32_Process.Create, which
#      creates the process outside the caller's job, relaying its output and exit
#      code. It also relaunches after step 1 so the updated script is what runs.
# Opt out per run with ORAMA_START_UPDATE=0 or ORAMA_JOB_ESCAPE=0.
$LauncherArgs = @($args)

function Update-RunCheckout {
    <#
    .SYNOPSIS
    Move a clean, detached run checkout to origin/main when it trails it.
    .PARAMETER Dir
    Git working tree to update.
    .PARAMETER Label
    Name used in the progress line (orama or PT).
    .OUTPUTS
    True when HEAD moved; false when it was already current, is on a branch, has
    uncommitted changes, is not behind origin/main, or the fetch failed.
    #>
    param([string]$Dir, [string]$Label)
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return $false }
    $prevEap = $ErrorActionPreference
    $prevPrompt = $env:GIT_TERMINAL_PROMPT
    $ErrorActionPreference = 'Continue'
    $env:GIT_TERMINAL_PROMPT = '0'
    try {
        $inside = & git -C $Dir rev-parse --is-inside-work-tree 2>$null
        if ($inside -ne 'true') { return $false }
        & git -C $Dir symbolic-ref -q HEAD *> $null
        if ($LASTEXITCODE -eq 0) {
            Write-Host "  [update] $Label is on a branch; leaving it as is"
            return $false
        }
        $dirty = & git -C $Dir status --porcelain --untracked-files=no 2>$null
        if ($dirty) {
            Write-Host "  [update] $Label has uncommitted changes; not updating"
            return $false
        }
        & git -C $Dir fetch -q origin main *> $null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  [update] $Label fetch of origin/main failed; starting the current checkout"
            return $false
        }
        $head = (& git -C $Dir rev-parse HEAD 2>$null | Out-String).Trim()
        $target = (& git -C $Dir rev-parse --verify -q 'refs/remotes/origin/main^{commit}' 2>$null | Out-String).Trim()
        if (-not $target -or $head -eq $target) { return $false }
        & git -C $Dir merge-base --is-ancestor $head $target *> $null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  [update] $Label HEAD is not an ancestor of origin/main; leaving it as is"
            return $false
        }
        & git -C $Dir checkout -q --detach $target *> $null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  [update] $Label checkout of origin/main failed; starting the current checkout"
            return $false
        }
        Write-Host ("  [update] {0} moved {1} -> {2} (origin/main)" -f $Label, $head.Substring(0, 8), $target.Substring(0, 8))
        return $true
    } finally {
        $ErrorActionPreference = $prevEap
        $env:GIT_TERMINAL_PROMPT = $prevPrompt
    }
}

function Get-LauncherJobState {
    <#
    .SYNOPSIS
    Report whether this process runs inside a job object that would hold the services.
    .DESCRIPTION
    Reading the innermost job's limit flags is not enough: with nested jobs every
    level must allow breakaway. So when this process is in a job, the probe starts a
    suspended cmd.exe with CREATE_BREAKAWAY_FROM_JOB, exactly as spawn_detached
    does, checks whether that child ended up outside every job, and terminates it.
    .OUTPUTS
    NotInJob, InJobBreakawayOk (children can leave the job), InJobNoBreakaway, or Unknown.
    #>
    if (-not ('OramaLauncherJobProbe' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
public static class OramaLauncherJobProbe {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO {
        public int cb; public string lpReserved; public string lpDesktop; public string lpTitle;
        public int dwX; public int dwY; public int dwXSize; public int dwYSize;
        public int dwXCountChars; public int dwYCountChars; public int dwFillAttribute; public int dwFlags;
        public short wShowWindow; public short cbReserved2; public IntPtr lpReserved2;
        public IntPtr hStdInput; public IntPtr hStdOutput; public IntPtr hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_INFORMATION { public IntPtr hProcess; public IntPtr hThread; public int dwProcessId; public int dwThreadId; }
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool result);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcess(string app, StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit,
        uint flags, IntPtr env, string cwd, ref STARTUPINFO si, out PROCESS_INFORMATION pi);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool TerminateProcess(IntPtr process, uint code);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr handle);
    public static string State() {
        bool inJob;
        if (!IsProcessInJob(GetCurrentProcess(), IntPtr.Zero, out inJob)) return "Unknown";
        if (!inJob) return "NotInJob";
        string exe = Path.Combine(Environment.SystemDirectory, "cmd.exe");
        STARTUPINFO si = new STARTUPINFO();
        si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        PROCESS_INFORMATION pi;
        // CREATE_SUSPENDED | CREATE_BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW
        const uint flags = 0x00000004 | 0x01000000 | 0x08000000;
        if (!CreateProcess(exe, new StringBuilder("\"" + exe + "\" /d /c exit 0"), IntPtr.Zero, IntPtr.Zero,
                false, flags, IntPtr.Zero, null, ref si, out pi)) {
            return "InJobNoBreakaway";
        }
        try {
            bool childInJob;
            if (!IsProcessInJob(pi.hProcess, IntPtr.Zero, out childInJob)) return "Unknown";
            return childInJob ? "InJobNoBreakaway" : "InJobBreakawayOk";
        } finally {
            TerminateProcess(pi.hProcess, 0);
            CloseHandle(pi.hThread);
            CloseHandle(pi.hProcess);
        }
    }
}
'@
    }
    try { return [OramaLauncherJobProbe]::State() } catch { return 'Unknown' }
}

function ConvertTo-LauncherLiteral {
    <#
    .SYNOPSIS
    Quote a string as a single-quoted PowerShell literal.
    #>
    param([string]$Value)
    return "'" + ($Value -replace "'", "''") + "'"
}

function Invoke-LauncherRelaunch {
    <#
    .SYNOPSIS
    Run this launcher again with the same arguments and return the child's exit code.
    .PARAMETER ScriptPath
    The launcher script to run (pass $PSCommandPath from script scope; inside a
    function it names the file that defines the function, not the running script).
    .PARAMETER Arguments
    The original launcher arguments.
    .PARAMETER OutsideJob
    Create the child through WMI so it is outside the caller's job object; its
    output goes to .logs\launcher.log and is relayed here while it runs.
    .PARAMETER LogDir
    Directory for launcher.log and launcher.rc.
    .OUTPUTS
    The child's exit code, or null when the WMI launch failed and the caller should continue in place.
    #>
    param([string]$ScriptPath, [string[]]$Arguments, [bool]$OutsideJob, [string]$LogDir)
    $hostExe = (Get-Process -Id $PID).Path
    if (-not $OutsideJob) {
        $env:ORAMA_START_RELAUNCHED = '1'
        & $hostExe -NoProfile -ExecutionPolicy Bypass -File $ScriptPath @Arguments
        return $LASTEXITCODE
    }

    $null = New-Item -ItemType Directory -Force -Path $LogDir
    $log = Join-Path $LogDir 'launcher.log'
    $rcFile = Join-Path $LogDir 'launcher.rc'
    Remove-Item -LiteralPath $log, $rcFile -ErrorAction SilentlyContinue
    $argText = ($Arguments | ForEach-Object { ConvertTo-LauncherLiteral $_ }) -join ' '
    $logLit = ConvertTo-LauncherLiteral $log
    $childScript = @"
`$ErrorActionPreference = 'Continue'
`$global:LASTEXITCODE = 0
`$rc = 1
try {
    & $(ConvertTo-LauncherLiteral $ScriptPath) $argText *> $logLit
    `$rc = `$LASTEXITCODE
} catch {
    `$_ | Out-String | Out-File -LiteralPath $logLit -Append
    `$rc = 1
}
Set-Content -LiteralPath $(ConvertTo-LauncherLiteral $rcFile) -Value `$rc -Encoding ascii
exit `$rc
"@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($childScript))
    $commandLine = '"{0}" -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {1}' -f $hostExe, $encoded

    # The child gets this process's environment (secrets stay off the command line).
    $envList = [System.Collections.Generic.List[string]]::new()
    foreach ($entry in [Environment]::GetEnvironmentVariables('Process').GetEnumerator()) {
        if (-not "$($entry.Key)".StartsWith('=')) { $envList.Add("$($entry.Key)=$($entry.Value)") }
    }
    $envList.Add('ORAMA_START_RELAUNCHED=1')

    try {
        $startup = New-CimInstance -ClassName Win32_ProcessStartup -Namespace root/cimv2 -ClientOnly -Property @{
            ShowWindow           = [uint16]0
            EnvironmentVariables = [string[]]$envList.ToArray()
        }
        $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
            CommandLine               = $commandLine
            CurrentDirectory          = (Get-Location).Path
            ProcessStartupInformation = $startup
        }
    } catch {
        Write-Host "  [job] WMI relaunch failed: $($_.Exception.Message)"
        return $null
    }
    if ($created.ReturnValue -ne 0) {
        Write-Host "  [job] WMI relaunch returned $($created.ReturnValue)"
        return $null
    }

    $child = $null
    try { $child = [System.Diagnostics.Process]::GetProcessById([int]$created.ProcessId); $null = $child.Handle } catch { $child = $null }
    Write-Host "  [job] relaunched outside the job object (PID $($created.ProcessId)); output follows, full log: $log"
    $reader = $null
    try {
        while ($true) {
            if (-not $reader -and (Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -ge 2) {
                $stream = [System.IO.File]::Open($log, 'Open', 'Read', 'ReadWrite, Delete')
                $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8, $true)
            }
            if ($reader) {
                $chunk = $reader.ReadToEnd()
                if ($chunk) { [Console]::Out.Write($chunk) }
            }
            if (-not $child -or $child.HasExited) {
                if ($reader) {
                    $chunk = $reader.ReadToEnd()
                    if ($chunk) { [Console]::Out.Write($chunk) }
                }
                break
            }
            Start-Sleep -Milliseconds 250
        }
    } finally {
        if ($reader) { $reader.Dispose() }
    }
    if (Test-Path -LiteralPath $rcFile) {
        $rcText = (Get-Content -LiteralPath $rcFile -Raw).Trim()
        if ($rcText -match '^-?\d+$') { return [int]$rcText }
    }
    if ($child) { return $child.ExitCode }
    return 1
}

$StartsServices = -not ($ReadOnlyMode -or $Discover)
if ($StartsServices -and $env:OS -eq 'Windows_NT' -and $env:ORAMA_START_RELAUNCHED -ne '1') {
    $codeUpdated = $false
    if ($env:ORAMA_START_UPDATE -ne '0' -and -not $RestartPortal) {
        $codeUpdated = Update-RunCheckout -Dir $RepoRoot -Label 'orama'
        $ptForUpdate = (Get-ListConfigValue -PathsFile $PathsFile -PathsVariable 'PtDir' -EnvironmentNames @('PERPETUA_TOOLS_PATH', 'PT_HOME', 'PERPETUA_TOOLS_ROOT', 'PERPETUATOOLSROOT') -DefaultValue '').Value
        if ($ptForUpdate -and (Test-Path -LiteralPath $ptForUpdate)) {
            $null = Update-RunCheckout -Dir $ptForUpdate -Label 'PT'
        }
    }
    $escapeJob = $false
    if ($env:ORAMA_JOB_ESCAPE -ne '0') {
        $jobState = Get-LauncherJobState
        if ($jobState -eq 'InJobNoBreakaway') {
            Write-Host '  [job] this shell is inside a job object that denies breakaway; services started from it would stop when its owner exits'
            $escapeJob = $true
        }
    }
    if ($escapeJob -or $codeUpdated) {
        $relaunchExit = Invoke-LauncherRelaunch -ScriptPath $PSCommandPath -Arguments $LauncherArgs -OutsideJob $escapeJob -LogDir $LogDir
        if ($null -ne $relaunchExit) { exit $relaunchExit }
        Write-Host '  [job] continuing in this process; services will stay inside the job object'
    }
}

# Gitignored env (.env → .env.local) before bind/token reads
$LoadLocalPs1 = Join-Path $RepoRoot 'scripts\env\load-local.ps1'
if (Test-Path $LoadLocalPs1) {
    & $LoadLocalPs1 -RepoRoot $RepoRoot
}

# glm-5.3-flash Ultimate Fallback — available when all other pathways are blocked
$Glm52EnvFile = Join-Path $env:USERPROFILE '.openclaw\.env.glm52'
$Glm52Available = $false
if (Test-Path $Glm52EnvFile) {
    # Source environment variables from glm-5.3-flash setup (Windows-compatible)
    $content = Get-Content $Glm52EnvFile -Raw
    $content -split "`n" | Where-Object { $_ -match '^\s*export\s+(\w+)=' } | ForEach-Object {
        if ($_ -match 'export\s+(\w+)=(.+)$') {
            $key = $Matches[1]
            $value = $Matches[2].Trim('"').Trim("'")
            if ($value -match '\$\(.*\)') {
                # Has shell substitution — skip for now
            } else {
                Set-Item -Path "env:$key" -Value $value -ErrorAction SilentlyContinue
            }
        }
    }
    if ($env:GLM52_API_KEY) {
        $Glm52Available = $true
    }
}

# ── Logging helpers ───────────────────────────────────────────────────────────
$LogStart   = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

function _Log {
    <#
    .SYNOPSIS
    Write a timestamped log line to the host and append it to .logs\startup-YYYYMMDD.log.
    .PARAMETER Level
    Severity label.
    .PARAMETER Stage
    Launcher stage tag.
    .PARAMETER Message
    Text to log.
    #>
    param([string]$Level, [string]$Stage, [string]$Message)
    $ts      = (Get-Date).ToString('HH:mm:ss')
    $elapsed = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - $LogStart
    $line    = "[$ts] $Level  [$Stage]  $Message  (+${elapsed}s)"
    Write-Host $line
    $null    = New-Item -ItemType Directory -Force -Path $LogDir
    Add-Content -Path (Join-Path $LogDir "startup-$(Get-Date -Format yyyyMMdd).log") -Value $line
}
function _Info  {
    <#
    .SYNOPSIS
    Log an INFO line; arguments are the stage and the message (see _Log).
    #>
    _Log 'INFO ' $args[0] $args[1] }
function _Warn  {
    <#
    .SYNOPSIS
    Log a WARN line; arguments are the stage and the message (see _Log).
    #>
    _Log 'WARN ' $args[0] $args[1] }
function _Err   {
    <#
    .SYNOPSIS
    Log an ERROR line; arguments are the stage and the message (see _Log).
    #>
    _Log 'ERROR' $args[0] $args[1] }

# ── Bootstrap helpers (venv probe / pip under a safe error policy) ────────────
# pip writes '[notice] new release available' to stderr; under
# $ErrorActionPreference='Stop' PowerShell 5.1 turns that into a terminating
# NativeCommandError whenever output is captured. Run native Python calls under
# 'Continue' and judge success by $LASTEXITCODE only. Single quotes inside
# python -c: PS 5.1 mangles embedded double quotes.
$script:BootstrapOutput = @()
function Bootstrap-RunPython {
    <#
    .SYNOPSIS
    Run a Python command during bootstrap, capturing output for later display.
    #>
    param([string]$Python, [string[]]$PyArgs)
    if (-not (Test-Path $Python)) {
        $script:BootstrapOutput = @("interpreter not found: $Python")
        return 127
    }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Python @PyArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    $script:BootstrapOutput = @($out | ForEach-Object { "$_" })
    return $code
}

function Bootstrap-TestImports {
    <#
    .SYNOPSIS
    Return $true when the given Python can import the modules in -Code.
    #>
    param([string]$Python, [string]$Code)
    if (-not (Test-Path $Python)) { return $false }
    # -I (isolated): ignore PYTHONPATH/user site left in the console by earlier
    # runs so they can neither satisfy nor break the probe.
    return ((Bootstrap-RunPython $Python @('-I', '-c', $Code)) -eq 0)
}

# The launcher (not the caller) resolved the PT directory: set the env vars and
# record them in the load-local.ps1 markers so a later run in the same console
# does not mistake them for a caller override.
function Set-LauncherPtEnv {
    <#
    .SYNOPSIS
    Point PERPETUA_TOOLS_ROOT (and optionally legacy vars) at the resolved PT checkout.
    #>
    param([string]$Dir, [switch]$RootOnly)
    $env:PERPETUA_TOOLS_ROOT = $Dir
    $env:ORAMA_LOADLOCAL_SET_PERPETUA_TOOLS_ROOT = $Dir
    if (-not $RootOnly) {
        $env:PERPETUA_TOOLS_PATH = $Dir
        $env:ORAMA_LOADLOCAL_SET_PERPETUA_TOOLS_PATH = $Dir
    }
}

function Bootstrap-ShowOutput {
    <#
    .SYNOPSIS
    Print the last captured bootstrap output lines to the host.
    #>
    foreach ($l in ($script:BootstrapOutput | Select-Object -Last 25)) { Write-Host "    $l" }
}

$OramaImportProbe = 'import uvicorn, fastapi, httpx'
$PtImportProbe = "import importlib.metadata as m, sys; m.version('perpetua-tools'); import requests, uvicorn; sys.exit(1 if any(((d.metadata['Name'] or '').lower().replace('_', '-') == 'orama-system') for d in m.distributions()) else 0)"

function Test-VenvDeclaredDeps {
    <#
    .SYNOPSIS
    Declared-dependency drift probe (F-C1), scoped to the project's own tree:
    'pip check' lines whose first token is -Project (normalised) fail the probe;
    only recognized, completed pip conflicts for unrelated packages warn.
    Missing project metadata or an incomplete check fails closed.
    With -RequireCryptography (Portal TLS
    on), 'import cryptography' must also succeed. On failure the offending
    lines are left in $script:BootstrapOutput for Bootstrap-ShowOutput.
    #>
    [OutputType([bool])]
    param([string]$Python, [string]$Project, [switch]$RequireCryptography)
    if (-not (Test-Path $Python)) { return $false }
    $Project = $Project.ToLower().Replace('_', '-')
    try {
        if ((Bootstrap-RunPython $Python @('-I', '-c', 'import importlib.metadata as m, sys; m.version(sys.argv[1])', $Project)) -ne 0) { return $false }
        $code = Bootstrap-RunPython $Python @('-m', 'pip', 'check', '--disable-pip-version-check')
    } catch {
        $script:BootstrapOutput = @("$_")
        return $false
    }
    # Pip may warn about a stale, invalid distribution while still completing a
    # healthy check. Keep every other warning fail-closed: they can describe
    # malformed metadata that makes the result untrustworthy.
    $lines = @($script:BootstrapOutput | ForEach-Object { "$_".Trim() } | Where-Object {
        $_ -and $_ -notmatch '^WARNING: Ignoring invalid distribution .+ \(.+\)$'
    })
    if ($code -eq 0) {
        if ($lines.Count -ne 1 -or $lines[0] -ne 'No broken requirements found.') { return $false }
    } elseif ($code -eq 1 -and $lines.Count -gt 0) {
        # Exit 1 alone also covers pip/import/metadata failures. Validate every
        # line before treating any of them as an unrelated-package warning.
        foreach ($line in $lines) {
            if ($line -notmatch '^\S+ \S+ (?:requires .+, which is not installed\.|has requirement .+, but you have .+\.)$') { return $false }
        }
        $own = @()
        foreach ($trim in $lines) {
            $first = ($trim -split '\s+')[0].ToLower().Replace('_', '-')
            if ($first -eq $Project) { $own += $trim } else { _Warn 'bootstrap' "pip check (unrelated to $Project): $trim" }
        }
        if ($own.Count -gt 0) {
            $script:BootstrapOutput = $own
            return $false
        }
    } else { return $false }
    if ($RequireCryptography) {
        try {
            if ((Bootstrap-RunPython $Python @('-I', '-c', 'import cryptography')) -ne 0) { return $false }
        } catch {
            $script:BootstrapOutput = @("$_")
            return $false
        }
    }
    return $true
}

function Test-PtVenvHealthy {
    <#
    .SYNOPSIS
    PT venv health: import probe plus declared-dependency drift (pip check, and
    cryptography when PORTAL_TLS_ENABLED is on).
    #>
    param([string]$Python)
    if (-not (Bootstrap-TestImports $Python $PtImportProbe)) { return $false }
    $needTls = $false
    if ($env:PORTAL_TLS_ENABLED) { $needTls = ($env:PORTAL_TLS_ENABLED.Trim().ToLower() -in @('1', 'true', 'yes')) }
    return (Test-VenvDeclaredDeps $Python -Project 'perpetua-tools' -RequireCryptography:$needTls)
}

function Get-ResilientPythonCandidates {
    <#
    .SYNOPSIS
    Interpreters to try when a checkout .venv fails its health probe.
    Explicit env wins, then the shared frugal venv, other user venvs, the
    canonical Perpetua-Tools checkout, the on-disk Perplexity-Tools name, and
    the Hermes venv. WindowsApps stubs are not real interpreters.
    #>
    $raw = @()
    foreach ($envName in @('ORAMASYS_PYTHON', 'PT_PYTHON', 'US_PYTHON')) {
        $value = [Environment]::GetEnvironmentVariable($envName, 'Process')
        if ($value) { $raw += $value }
    }
    if ($env:USERPROFILE) {
        $raw += (Join-Path $env:USERPROFILE '.venvs\oramasys-dev\Scripts\python.exe')
        $venvsRoot = Join-Path $env:USERPROFILE '.venvs'
        if (Test-Path -LiteralPath $venvsRoot) {
            foreach ($dir in (Get-ChildItem -LiteralPath $venvsRoot -Directory -ErrorAction SilentlyContinue)) {
                $raw += (Join-Path $dir.FullName 'Scripts\python.exe')
            }
        }
    }
    $parent = Split-Path -Parent $RepoRoot
    foreach ($name in @('Perpetua-Tools', 'Perplexity-Tools')) {
        $raw += (Join-Path $parent "$name\.venv\Scripts\python.exe")
    }
    if ($env:LOCALAPPDATA) {
        $raw += (Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\python.exe')
    }
    $raw += (Join-Path $RepoRoot '.venv\Scripts\python.exe')
    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -and $cmd.Source -notmatch '\\WindowsApps\\') { $raw += $cmd.Source }
    }
    $seen = @{}
    $out = @()
    foreach ($item in $raw) {
        if (-not $item -or $item -match '\\WindowsApps\\') { continue }
        if (-not (Test-Path -LiteralPath $item)) { continue }
        $full = (Resolve-Path -LiteralPath $item).Path
        if ($seen.ContainsKey($full)) { continue }
        $seen[$full] = $true
        $out += $full
    }
    return $out
}

function Repair-MissingPip {
    <#
    .SYNOPSIS
    A uv-built venv can import its packages and still have no pip module.
    Seed pip from ensurepip when that module is present. Do not download anything.
    #>
    param([string]$Python)
    if (-not $Python -or -not (Test-Path -LiteralPath $Python)) { return $false }
    if ((Bootstrap-RunPython $Python @('-c', 'import pip')) -eq 0) { return $true }
    if ((Bootstrap-RunPython $Python @('-c', 'import ensurepip')) -ne 0) { return $false }
    _Info 'bootstrap' "pip module missing — seeding ensurepip ($Python)"
    return ((Bootstrap-RunPython $Python @('-m', 'ensurepip', '--upgrade')) -eq 0)
}

function Find-HealthyInterpreter {
    <#
    .SYNOPSIS
    Return the first remembered interpreter that passes the import probe and
    declared-dependency check. Seeds pip only after the imports already pass,
    so an unrelated venv is not modified just for appearing on the list.
    #>
    param(
        [string]$Project,
        [string]$ImportProbe,
        [string]$Exclude,
        [switch]$PtProbe
    )
    $excludeFull = $null
    if ($Exclude -and (Test-Path -LiteralPath $Exclude)) {
        $excludeFull = (Resolve-Path -LiteralPath $Exclude).Path
    }
    foreach ($candidate in @(Get-ResilientPythonCandidates)) {
        $full = (Resolve-Path -LiteralPath $candidate).Path
        if ($excludeFull -and $full -eq $excludeFull) { continue }
        $probe = if ($PtProbe) { $PtImportProbe } else { $ImportProbe }
        if (-not (Bootstrap-TestImports $full $probe)) { continue }
        $null = Repair-MissingPip -Python $full
        $healthy = if ($PtProbe) { Test-PtVenvHealthy $full } else {
            (Test-VenvDeclaredDeps $full -Project $Project)
        }
        if ($healthy) { return $full }
    }
    return $null
}

function Get-RepoRootFromVenvPython {
    <#
    .SYNOPSIS
    Map <checkout>\.venv\Scripts\python.exe back to that checkout when it is a PT tree.
    #>
    param([string]$Python)
    $scripts = Split-Path -Parent $Python
    $venv = Split-Path -Parent $scripts
    $repo = Split-Path -Parent $venv
    if ((Split-Path -Leaf $venv) -eq '.venv' -and (Test-Path (Join-Path $repo 'orchestrator\fastapi_app.py'))) {
        return $repo
    }
    return $null
}

function Get-WindowsInstallBasePython {
    <#
    .SYNOPSIS
    Base interpreter for a last-resort venv create. Prefer one that already has
    pip, then one that can seed pip with ensurepip. Never the WindowsApps stub.
    #>
    $withEnsure = @()
    foreach ($candidate in @(Get-ResilientPythonCandidates)) {
        if ((Bootstrap-RunPython $candidate @('-c', 'import pip')) -eq 0) { return $candidate }
        if ((Bootstrap-RunPython $candidate @('-c', 'import ensurepip')) -eq 0) { $withEnsure += $candidate }
    }
    if ($withEnsure.Count -gt 0) { return $withEnsure[0] }
    return $null
}

function Invoke-IdempotentWindowsInstall {
    <#
    .SYNOPSIS
    Last resort. Create the checkout venv only when its python is missing, seed
    pip, then install the project. A second run with a healthy venv does no work.
    #>
    param(
        [string]$VenvDir,
        [string]$ProjectDir
    )
    $venvPy = Join-Path $VenvDir 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPy)) {
        $base = Get-WindowsInstallBasePython
        if (-not $base) { return $false }
        _Info 'bootstrap' "last resort — creating $VenvDir with $base"
        if ((Bootstrap-RunPython $base @('-m', 'venv', $VenvDir)) -ne 0) {
            Bootstrap-ShowOutput
            return $false
        }
    }
    if (-not (Repair-MissingPip -Python $venvPy)) { return $false }
    if (-not (Test-Path -LiteralPath $ProjectDir)) { return $false }
    $pyproject = Join-Path $ProjectDir 'pyproject.toml'
    $reqs = Join-Path $ProjectDir 'requirements.txt'
    if (-not ((Test-Path -LiteralPath $pyproject) -or (Test-Path -LiteralPath $reqs))) { return $false }
    _Info 'bootstrap' "last resort — idempotent install in $ProjectDir"
    Push-Location $ProjectDir
    try {
        if (Test-Path -LiteralPath $pyproject) {
            $code = Bootstrap-RunPython $venvPy @('-m', 'pip', 'install', '--disable-pip-version-check', '-e', '.')
        } else {
            $code = Bootstrap-RunPython $venvPy @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', 'requirements.txt')
        }
    } finally {
        Pop-Location
    }
    if ($code -ne 0) { Bootstrap-ShowOutput }
    return ($code -eq 0)
}

function Heal-PtVenv {
    <#
    .SYNOPSIS
    Repair the Perpetua-Tools virtual environment when imports fail.
    #>
    param([string]$PtDir)
    $venvDir = Join-Path $PtDir '.venv'
    $venvPy  = Join-Path $venvDir 'Scripts\python.exe'
    $null = Repair-MissingPip -Python $venvPy
    if (Test-PtVenvHealthy $venvPy) { return }
    $adoptedPt = Find-HealthyInterpreter -Project 'perpetua-tools' -PtProbe -Exclude $venvPy
    if ($adoptedPt) {
        $script:PtPythonAdopted = $adoptedPt
        _Info 'bootstrap' "PT .venv unusable — using $adoptedPt"
        return
    }
    $hasPyproject = Test-Path (Join-Path $PtDir 'pyproject.toml')
    $hasReqs      = Test-Path (Join-Path $PtDir 'requirements.txt')
    if (-not ($hasPyproject -or $hasReqs)) {
        _Warn 'bootstrap' "PT has neither pyproject.toml nor requirements.txt in $PtDir — PT service will likely fail to start"
        return
    }
    if (Test-Path $venvPy) {
        _Info 'bootstrap' "PT .venv at $venvDir failed its health probe (import probe, pip check on perpetua-tools, cryptography under Portal TLS, or a stray orama-system) — repairing ..."
    } else {
        _Info 'bootstrap' "PT .venv not found — creating one at $venvDir ..."
        if (-not (Invoke-IdempotentWindowsInstall -VenvDir $venvDir -ProjectDir $PtDir)) {
            _Err 'bootstrap' "last-resort Windows install failed for $PtDir"
            exit 1
        }
    }
    # A previous launcher run installed orama-system here (pip -r ran from the
    # wrong cwd); remove it so the venv holds the right package only.
    $null = Bootstrap-RunPython $venvPy @('-m', 'pip', 'uninstall', '-y', 'orama-system', '--disable-pip-version-check')
    # The stray package alone may have been the only problem: re-probe and skip
    # the (network-dependent) reinstall when the venv is already usable.
    if (Test-PtVenvHealthy $venvPy) {
        _Info 'bootstrap' 'PT .venv ready (removed stray orama-system)'
        return
    }
    # PT's requirements.txt is '-e .', which pip resolves against the CURRENT
    # directory, so the install must run with PtDir as cwd.
    Push-Location $PtDir
    try {
        if ($hasPyproject) {
            $code = Bootstrap-RunPython $venvPy @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-e', '.')
        } else {
            $code = Bootstrap-RunPython $venvPy @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', 'requirements.txt')
        }
    } finally {
        Pop-Location
    }
    if ($code -ne 0) {
        Bootstrap-ShowOutput
        _Err 'bootstrap' "PT dependency install failed (pip exit $code) in $PtDir"
        exit 1
    }
    if (-not (Test-PtVenvHealthy $venvPy)) {
        Bootstrap-ShowOutput
        _Err 'bootstrap' "PT .venv still unusable after install (import probe, pip check or cryptography check failed) at $venvDir"
        exit 1
    }
    _Info 'bootstrap' 'PT .venv ready'
}

# ── Fresh-install bootstrap ────────────────────────────────────────────────────
# On a brand-new clone, .venv doesn't exist yet and Get-BestPython below throws
# "Python not found" — the operator has to already know to run install.ps1
# first. Detect that and run it automatically. Idempotent: install.ps1 itself
# no-ops (venv/deps already present, LM Studio port already OK) once bootstrap
# has run, so this check + call is cheap and safe on every subsequent
# start.ps1 invocation — the Test-Path guard just skips the call entirely once
# .venv exists.
$VenvPythonMarker = Join-Path $RepoRoot '.venv\Scripts\python.exe'
# F2: python.exe existing is not enough (a half-built venv from an aborted pip
# run has python.exe but no uvicorn); probe the third-party imports as well.
# Read-only modes (F23) never install or repair anything.
if (-not $ReadOnlyMode) {
    if (-not ((Bootstrap-TestImports $VenvPythonMarker $OramaImportProbe) -and (Test-VenvDeclaredDeps $VenvPythonMarker -Project 'orama-system'))) {
        $probePy = $VenvPythonMarker
        $null = Repair-MissingPip -Python $probePy
        $repaired = (Test-Path -LiteralPath $probePy) -and (Bootstrap-TestImports $probePy $OramaImportProbe) -and (Test-VenvDeclaredDeps $probePy -Project 'orama-system')
        if (-not $repaired) {
            $adoptedUs = Find-HealthyInterpreter -Project 'orama-system' -ImportProbe $OramaImportProbe -Exclude $probePy
            if ($adoptedUs) {
                _Info 'bootstrap' "checkout .venv unusable — using $adoptedUs"
                $script:UsPythonAdopted = $adoptedUs
                $VenvPythonMarker = $adoptedUs
                $repaired = $true
            }
        }
        if (-not $repaired) {
            _Info 'bootstrap' 'last resort — idempotent Windows install of orama-system'
            if (Invoke-IdempotentWindowsInstall -VenvDir (Join-Path $RepoRoot '.venv') -ProjectDir $RepoRoot) {
                $installedPy = $VenvPythonMarker
                $repaired = (Test-Path -LiteralPath $installedPy) -and (Bootstrap-TestImports $installedPy $OramaImportProbe) -and (Test-VenvDeclaredDeps $installedPy -Project 'orama-system')
            }
        }
        if ($repaired) {
            _Info 'bootstrap' 'orama interpreter ready'
        } else {
        $InstallScript = Join-Path $ScriptDir 'install.ps1'
        if ($env:ORAMA_BOOTSTRAP_ACTIVE -eq '1') {
            # install.ps1 itself launches 'start.ps1 --discover'; never recurse.
            _Warn 'bootstrap' 'orama .venv not yet complete inside install.ps1 — skipping nested bootstrap'
        } elseif (Test-Path $InstallScript) {
            _Info 'bootstrap' 'orama .venv missing or incomplete — running install.ps1 (bootstrap/heal)...'
            $env:ORAMA_BOOTSTRAP_ACTIVE = '1'
            try {
                & $InstallScript
            } finally {
                Remove-Item Env:\ORAMA_BOOTSTRAP_ACTIVE -ErrorAction SilentlyContinue
            }
            if (-not ((Bootstrap-TestImports $VenvPythonMarker $OramaImportProbe) -and (Test-VenvDeclaredDeps $VenvPythonMarker -Project 'orama-system'))) {
                Bootstrap-ShowOutput
                _Err 'bootstrap' 'install.ps1 completed but the orama .venv still fails import probe or pip check (uvicorn, fastapi, httpx, orama-system) — see output above'
                exit 1
            }
            _Info 'bootstrap' 'install.ps1 complete — continuing start.ps1'
        } else {
            _Warn 'bootstrap' "install.ps1 not found at $InstallScript — Python detection below may fail"
        }
        }
    }
}

# ── Python detection ──────────────────────────────────────────────────────────
function Get-BestPython {
    <#
    .SYNOPSIS
    Pick a Python interpreter: the .venv under the directory when present, else python, python3 or py from PATH.
    .OUTPUTS
    The interpreter path. Throws when none is found.
    #>
    param([string]$Dir)
    $venv = Join-Path $Dir '.venv\Scripts\python.exe'
    if (Test-Path $venv) { return $venv }
    foreach ($candidate in @('python', 'python3', 'py')) {
        try {
            $p = (Get-Command $candidate -ErrorAction SilentlyContinue)
            if ($p) { return $p.Source }
        } catch {}
    }
    throw 'Python not found. Install Python 3.10+ and add it to PATH.'
}

# ── PT directory discovery ────────────────────────────────────────────────────
function Find-PtDir {
    <#
    .SYNOPSIS
    Locate the Perpetua-Tools checkout (one containing orchestrator\fastapi_app.py).
    Checks the PT environment variables, OPENCLAW_HOME, a sibling perplexity-api checkout, then sibling directories of the repo.
    .OUTPUTS
    The directory path, or null when none is found.
    #>
    foreach ($root in @(
        $env:PERPETUA_TOOLS_PATH,
        $env:PT_HOME,
        $env:PERPETUA_TOOLS_ROOT,
        $env:PERPETUATOOLSROOT
    )) {
        if ($root -and (Test-Path (Join-Path $root 'orchestrator\fastapi_app.py'))) {
            return $root
        }
    }
    if ($env:OPENCLAW_HOME) {
        $ocPt = Join-Path $env:OPENCLAW_HOME 'Perpetua-Tools'
        if (Test-Path (Join-Path $ocPt 'orchestrator\fastapi_app.py')) { return $ocPt }
    }
    $candidate = Resolve-Path (Join-Path $RepoRoot '..\perplexity-api\Perpetua-Tools') -ErrorAction SilentlyContinue
    if ($candidate -and (Test-Path (Join-Path $candidate 'orchestrator\fastapi_app.py'))) {
        return $candidate.Path
    }
    # Walk siblings
    $parent = Split-Path -Parent $RepoRoot
    foreach ($d in (Get-ChildItem -Path $parent -Directory)) {
        $check = Join-Path $d.FullName 'orchestrator\fastapi_app.py'
        if (Test-Path $check) { return $d.FullName }
    }
    return $null
}

# ── Load / write .paths.ps1 ───────────────────────────────────────────────────
$PtDir     = $null
$PtPython  = $null
$UsPython  = $null

if (Test-Path $PathsFile) {
    . $PathsFile
    _Info 'path' "Loaded $PathsFile"
}

if (-not $PtDir) {
    $PtDir = Find-PtDir
    _Info 'path' "PT_DIR discovered: $PtDir"
}
if ((Get-Variable -Name UsPythonAdopted -Scope Script -ErrorAction SilentlyContinue) -and $script:UsPythonAdopted) { $UsPython = $script:UsPythonAdopted }
if (-not $UsPython) {
    $UsPython = Get-BestPython $RepoRoot
}
$PathsNeedRewrite = $false
if ($PtDir) {
    $PtVenvPython = Join-Path $PtDir '.venv\Scripts\python.exe'
    # F11: probe/heal PT's venv (perpetua-tools metadata + requests + uvicorn,
    # no stray orama-system); the install runs with PtDir as cwd. Read-only
    # modes only resolve the path.
    if (-not $ReadOnlyMode) { Heal-PtVenv -PtDir $PtDir }
    # Always prefer the venv python once it exists, even over a cached
    # $PtPython from an older .paths.ps1 written before PT had a venv —
    # otherwise a stale cache silently keeps using the dep-less system
    # Python forever and PT never starts, no matter how many times the
    # bootstrap above (re)creates the venv. An adopted interpreter from
    # another remembered location wins over a checkout .venv that just failed.
    if ((Get-Variable -Name PtPythonAdopted -Scope Script -ErrorAction SilentlyContinue) -and $script:PtPythonAdopted) {
        $adoptedRepo = Get-RepoRootFromVenvPython $script:PtPythonAdopted
        $portalTlsOn = ("$($env:PORTAL_TLS_ENABLED)").Trim().ToLowerInvariant() -in @('1', 'true', 'yes', 'on')
        $adoptedHasTls = $true
        if ($portalTlsOn -and $adoptedRepo) {
            $adoptedHasTls = Test-Path (Join-Path $adoptedRepo 'orchestrator\portal_tls_proxy.py')
        }
        # A healthy shared interpreter (no checkout mapping) is kept on the
        # existing $PtDir. Checkout-specific TLS files are checked only when
        # switching $PtDir to the adopted checkout.
        if ($adoptedRepo -and -not $adoptedHasTls) {
            _Warn 'path' "adopted PT checkout has no portal_tls_proxy.py while Portal TLS is enabled; keeping $PtDir"
            if (Test-Path -LiteralPath $PtVenvPython) {
                $PtPython = $PtVenvPython
                $PathsNeedRewrite = $true
            }
        } else {
            $PtPython = $script:PtPythonAdopted
            if ($adoptedRepo -and $adoptedRepo -ne $PtDir) {
                $PtDir = $adoptedRepo
                _Info 'path' "PT_DIR switched to healthy checkout: $PtDir"
            }
            $PathsNeedRewrite = $true
        }
    } elseif ((Test-Path $PtVenvPython) -and $PtPython -ne $PtVenvPython) {
        $PtPython = $PtVenvPython
        $PathsNeedRewrite = $true
    }
}
if (-not $PtPython -and $PtDir) {
    $PtPython = Get-BestPython $PtDir
}

# F4: write .paths.ps1 exactly once. Read-only modes (F23) never write it
# (they resolve paths in memory); --discover always does.
if ($Discover -or (-not $ReadOnlyMode -and ($PathsNeedRewrite -or -not (Test-Path $PathsFile)))) {
    @"
# .paths.ps1 — auto-generated by .\platform\windows\start.ps1 on $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
# Edit to override. Regenerate: Remove-Item .paths.ps1; .\platform\windows\start.ps1 --discover

`$PtDir    = '$PtDir'
`$PtPython = '$PtPython'
`$UsPython = '$UsPython'
"@ | Set-Content -Path $PathsFile -Encoding UTF8
    Write-Host "  Paths written to $PathsFile"
    if ($Discover) { exit 0 }
}

function Get-BindHost {
    <#
    .SYNOPSIS
    Resolve the bind host for a service: wildcard when the LAN switch is truthy, else the host variable, else the default (loopback).
    .PARAMETER LanEnv
    Name of the LAN-bind switch variable.
    .PARAMETER HostEnv
    Name of the explicit host variable.
    #>
    param([string]$LanEnv, [string]$HostEnv, [string]$Default = '127.0.0.1')
    $lan = [Environment]::GetEnvironmentVariable($LanEnv, 'Process')
    if ($lan -and $lan.Trim().ToLower() -in @('1', 'true', 'yes')) {
        return '0.0.0.0'
    }
    $hostVal = [Environment]::GetEnvironmentVariable($HostEnv, 'Process')
    if ($hostVal -and $hostVal.Trim()) { return $hostVal.Trim() }
    return $Default
}

# ── Port config ───────────────────────────────────────────────────────────────
$PtPort     = if ($env:PT_PORT)     { [int]$env:PT_PORT }     else { 8000 }
$UsPort     = if ($env:US_PORT)     { [int]$env:US_PORT }     else { 8001 }
$PortalPort = if ($env:PORTAL_PORT) { [int]$env:PORTAL_PORT } else { 8002 }
$PortalUrl  = "http://localhost:$PortalPort"

if ($LanPeer) {
    $portalTlsChoice = ("$($env:PORTAL_TLS_ENABLED)").Trim().ToLowerInvariant()
    if ($portalTlsChoice -in @('0', 'false', 'no', 'off')) {
        if (-not $env:PORTAL_BIND_LAN) { $env:PORTAL_BIND_LAN = '1' }
        _Info 'lan-peer' 'PORTAL_TLS_ENABLED is off; the portal stays on plain HTTP'
    } else {
        # Peers reach this host on the TLS port. Turn that front end on now,
        # before any service is started, instead of leaving it for a later run.
        $env:PORTAL_TLS_ENABLED = '1'
        _Info 'lan-peer' 'startup includes the Portal TLS front end so peers can reach this host'
    }
    if (-not $env:ORAMA_BIND_LAN)  { $env:ORAMA_BIND_LAN  = '1' }
    if (-not $env:PT_BIND_LAN)     { $env:PT_BIND_LAN     = '1' }
    _Info 'lan-peer' 'LAN bind env set (PT and orama bind 0.0.0.0; the portal TLS port is the peer entry)'
}

$PtHost     = Get-BindHost 'PT_BIND_LAN' 'PT_HOST'
$UsHost     = Get-BindHost 'ORAMA_BIND_LAN' 'ORAMASYS_HOST'
$PortalHost = Get-BindHost 'PORTAL_BIND_LAN' 'PORTAL_HOST'

function Sync-ControlPlaneToken {
    <#
    .SYNOPSIS
    Ensure ORAMA_CONTROL_PLANE_TOKEN is set for LAN use.
    Keeps a real value already in the environment, else loads PT .state\control_plane_token, else generates a random token and saves it there.
    #>
    if ($env:ORAMA_CONTROL_PLANE_TOKEN -and $env:ORAMA_CONTROL_PLANE_TOKEN -notmatch '^<') { return }
    if (-not $PtDir) { return }
    $tokenPath = Join-Path $PtDir '.state\control_plane_token'
    $stateDir = Split-Path $tokenPath -Parent
    if (-not (Test-Path $stateDir)) { New-Item -ItemType Directory -Force -Path $stateDir | Out-Null }
    if (Test-Path $tokenPath) {
        $existing = (Get-Content $tokenPath -Raw).Trim()
        if ($existing) {
            $env:ORAMA_CONTROL_PLANE_TOKEN = $existing
            _Info 'lan-peer' 'ORAMA_CONTROL_PLANE_TOKEN loaded from PT .state'
            return
        }
    }
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $generated = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
    Set-Content -Path $tokenPath -Value $generated -NoNewline -Encoding UTF8
    $env:ORAMA_CONTROL_PLANE_TOKEN = $generated
    _Warn 'lan-peer' 'Generated ORAMA_CONTROL_PLANE_TOKEN — copy PT/.state/control_plane_token to Mac .env.local'
}

function Test-LanBindConfigured {
    <#
    .SYNOPSIS
    Return true when any of PORTAL_BIND_LAN, ORAMA_BIND_LAN or PT_BIND_LAN is set to 1, true or yes.
    #>
    foreach ($name in @('PORTAL_BIND_LAN', 'ORAMA_BIND_LAN', 'PT_BIND_LAN')) {
        # Set-StrictMode -Version Latest throws on .Value against a $null
        # Get-Item result (e.g. a fresh install where none of these env vars
        # are set yet) — guard the item before dereferencing it.
        $item = Get-Item -Path "Env:$name" -ErrorAction SilentlyContinue
        if ($item -and $item.Value -match '^(1|true|yes)$') { return $true }
    }
    return $false
}

if (-not $ReadOnlyMode -and ($LanPeer -or (Test-LanBindConfigured))) {
    _Warn 'svc' 'LAN bind enabled (PT_BIND_LAN/ORAMA_BIND_LAN/PORTAL_BIND_LAN) — control-plane APIs are reachable on the network'
    $MeshScript = Join-Path $RepoRoot 'scripts\mesh\Invoke-MeshLocalCache.ps1'
    if (Test-Path $MeshScript) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $MeshScript -RepoRoot $RepoRoot -Python $UsPython -Mode LanBind
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Error 'scripts\mesh\Invoke-MeshLocalCache.ps1 missing — GOSSIP gate cannot run for LAN bind'
        exit 1
    }
    Sync-ControlPlaneToken
    $weak = @('', 'change-me-before-network-use', 'changeme', 'change-me', 'placeholder', 'test', 'secret')
    $tokenVal = $env:ORAMA_CONTROL_PLANE_TOKEN
    if ($null -eq $tokenVal) { $tokenVal = '' }
    if ($weak -contains $tokenVal.Trim().ToLower()) {
        Write-Error 'LAN bind requires a strong ORAMA_CONTROL_PLANE_TOKEN (set in .env.local or generated in PT/.state/control_plane_token)'
        exit 1
    }
}

function Topo-MaskSecrets([string]$Text) {
    <#
    .SYNOPSIS
    Mask secret-bearing values in captured text.
    #>
    # Mask secret-bearing values in captured child output: JSON string values
    # (keys with underscores/hyphens, escaped quotes inside the value),
    # key=value pairs, and Bearer credentials. Applied before console AND log.
    $keys = '[\w-]*(?:token|secret|authorization|api[_-]?key|password|passwd|credential)[\w-]*'
    $Text = $Text -replace ('(?i)("' + $keys + '"\s*:\s*")(?:[^"\\]|\\.)*(")'), '$1***$2'
    $Text = $Text -replace ('(?i)(\b' + $keys + '\s*[=:]\s*)(?:Bearer\s+)?[^\s,;"'']+'), '$1***'
    $Text = $Text -replace '(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+', '$1***'
    return $Text
}

function Topo-WriteProbeOutput {
    <#
    .SYNOPSIS
    Print captured child output to host and startup log with secrets masked.
    #>
    # Show captured child output on the host and in the startup log; mask any
    # token-like JSON values before printing.
    param([string]$Tag, $Lines)
    foreach ($ln in @($Lines)) {
        $s = "$ln"
        if (-not $s.Trim()) { continue }
        $s = Topo-MaskSecrets $s
        Write-Host "  [$Tag] $s"
        try {
            $null = New-Item -ItemType Directory -Force -Path $LogDir
            Add-Content -Path (Join-Path $LogDir "startup-$(Get-Date -Format yyyyMMdd).log") -Value "  [$Tag] $s"
        } catch {}
    }
}

function Get-PemCertSha256 {
    <#
    .SYNOPSIS
    SHA-256 (lowercase hex) of the DER certificate in a PEM file that holds exactly one PEM block, a CERTIFICATE.
    .OUTPUTS
    The hex string, or an empty string when the file is unreadable, has no certificate, or has any other or extra
    PEM block (a second certificate, a TRUSTED CERTIFICATE, a key), since the TLS library would trust those too.
    #>
    param([string]$Path)
    try {
        $text = Get-Content -Raw -LiteralPath $Path -ErrorAction Stop
        $markers = [regex]::Matches($text, '-----BEGIN [A-Z0-9 ]+-----')
        if ($markers.Count -ne 1 -or $markers[0].Value -ne '-----BEGIN CERTIFICATE-----') { return '' }
        $blocks = [regex]::Matches($text, '-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----', 'Singleline')
        if ($blocks.Count -ne 1) { return '' }
        $der = [Convert]::FromBase64String(($blocks[0].Groups[1].Value -replace '\s', ''))
        $hash = [System.Security.Cryptography.SHA256]::Create().ComputeHash($der)
        return (($hash | ForEach-Object { $_.ToString('x2') }) -join '')
    } catch {
        return ''
    }
}

function Get-PeerTlsPortArgs {
    <#
    .SYNOPSIS
    Decide whether LAN peer calls use the peer's HTTPS front end and return the port arguments.
    .DESCRIPTION
    The peer (Mac) portal listens on loopback behind a TLS front end, so plain-http peer calls are
    refused by design and tokens must never travel over http. A CA found on disk is NOT trusted
    just because it is there: anyone who can write to a searched folder could plant one and receive
    the control-plane tokens. A CA is used only when the operator authenticated it:
      - PEER_PORTAL_TLS_ENABLED set to 0/false/no/off keeps the legacy http behaviour;
      - PEER_CA_FILE (existing file) is the operator's explicit choice; when PEER_CA_SHA256 is also
        set the file must be a single certificate with exactly that SHA-256 or this throws;
      - with PEER_CA_SHA256 alone (the operator-confirmed SHA-256 of the CA certificate, hex, colons
        allowed), the newest mac-ca-*\orama-lan-ca.pem in the repo root or up to three parent folders
        whose single certificate matches that fingerprint is used; non-matching files are ignored;
      - with neither, no CA is used and nothing changes.
    With a CA, PEER_PORTAL_TLS_ENABLED=1 and PEER_CA_FILE are set for this process only, and the peer
    port is PEER_PORTAL_TLS_PORT (default 8443). A malformed or out-of-range port throws.
    The local Portal port (PORTAL_PORT) is never changed. System trust stores and SSL_CERT_FILE are
    never touched.
    .OUTPUTS
    String array: '--portal-port', '<port>' when the peer is reached over https, otherwise empty.
    #>
    $flag = ("$($env:PEER_PORTAL_TLS_ENABLED)").Trim().ToLowerInvariant()
    if ($flag -in @('0', 'false', 'no', 'off')) { return @() }
    $want = ("$($env:PEER_CA_SHA256)" -replace '[\s:]', '').ToLowerInvariant()
    if ($want -and $want -notmatch '^[0-9a-f]{64}$') {
        throw 'PEER_CA_SHA256 must be 64 hex characters (the SHA-256 of the CA certificate)'
    }
    $ca = ''
    if ($env:PEER_CA_FILE -and (Test-Path -LiteralPath $env:PEER_CA_FILE -PathType Leaf)) {
        $ca = $env:PEER_CA_FILE
        if ($want -and (Get-PemCertSha256 $ca) -ne $want) {
            throw 'PEER_CA_FILE is not a single certificate matching PEER_CA_SHA256; refusing to trust it'
        }
    } elseif ($want) {
        $dir = $RepoRoot
        for ($i = 0; $i -le 3 -and $dir -and -not $ca; $i++) {
            $hit = Get-ChildItem -LiteralPath $dir -Directory -Filter 'mac-ca-*' -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending |
                ForEach-Object { Join-Path $_.FullName 'orama-lan-ca.pem' } |
                Where-Object { (Test-Path -LiteralPath $_ -PathType Leaf) -and ((Get-PemCertSha256 $_) -eq $want) } |
                Select-Object -First 1
            if ($hit) { $ca = $hit }
            $dir = Split-Path -Parent $dir
        }
        if (-not $ca) { _Warn 'lan-peer' 'no mac-ca-* file matches PEER_CA_SHA256; peer stays on http (tokens are refused there)' }
    }
    $enabled = $flag -in @('1', 'true', 'yes', 'on')
    if (-not $ca -and -not $enabled) { return @() }
    $env:PEER_PORTAL_TLS_ENABLED = '1'
    if ($ca) {
        $env:PEER_CA_FILE = $ca
        if ($want) {
            $env:PEER_CA_SHA256 = $want
        }
    }
    $port = 8443
    if ($env:PEER_PORTAL_TLS_PORT) {
        if ($env:PEER_PORTAL_TLS_PORT -notmatch '^[0-9]{1,5}$' -or [int]$env:PEER_PORTAL_TLS_PORT -lt 1 -or [int]$env:PEER_PORTAL_TLS_PORT -gt 65535) {
            throw 'PEER_PORTAL_TLS_PORT must be a TCP port between 1 and 65535'
        }
        $port = [int]$env:PEER_PORTAL_TLS_PORT
    }
    _Info 'lan-peer' "peer calls use https on port $port (CA authenticated, trusted for this process only)"
    return @('--portal-port', "$port")
}

function Get-PeerOutboxRemapArgs {
    <#
    .SYNOPSIS
    Arguments that let flush-outbox resend items queued on the plain portal port to the peer's https port.
    .DESCRIPTION
    Items queued before peer TLS was on keep their stored http port, so with https enabled they would be
    retried as https on the plain port and stay queued forever. When https is active and MAC_IP names the
    peer, this maps the plain portal port (PORTAL_PORT, default 8002) to the https port for items stored
    for that peer only. Other peers and operator-approved destinations are never remapped.
    .OUTPUTS
    String array of flush-outbox arguments, or empty when https is not active or MAC_IP is unset.
    #>
    $enabled = ("$($env:PEER_PORTAL_TLS_ENABLED)").Trim().ToLowerInvariant() -in @('1', 'true', 'yes', 'on')
    if (-not $enabled -or -not $env:MAC_IP -or -not ($env:PEER_CA_FILE -or $env:PEER_PINNED_FINGERPRINTS)) { return @() }
    $tls = 8443
    if ($env:PEER_PORTAL_TLS_PORT -match '^[0-9]{1,5}$') { $tls = [int]$env:PEER_PORTAL_TLS_PORT }
    $plain = 8002
    if ($env:PORTAL_PORT -match '^[0-9]{1,5}$') { $plain = [int]$env:PORTAL_PORT }
    if ($plain -eq $tls) { return @() }
    return @('--remap-port', "${plain}:${tls}", '--remap-peer-ip', "$($env:MAC_IP)")
}

function Invoke-LanPeerProbe {
    <#
    .SYNOPSIS
    Run probe_lan_peer.py --json against the LAN peer with output captured, masked and logged.
    .OUTPUTS
    True when the probe exits 0; false when it fails or the script is missing.
    #>
    $probe = Join-Path $RepoRoot 'bin\orama-system\skills\hermes-harness\scripts\probe_lan_peer.py'
    if (-not (Test-Path $probe)) {
        _Warn 'lan-peer' "probe script missing: $probe"
        return $false
    }
    Sync-ControlPlaneToken
    if ($PtDir) { Set-LauncherPtEnv -Dir $PtDir -RootOnly }
    _Info 'lan-peer' 'running probe_lan_peer.py --json ...'
    try {
        $peerPortArgs = @(Get-PeerTlsPortArgs)
    } catch {
        _Warn 'lan-peer' "peer TLS configuration rejected: $($_.Exception.Message)"
        return $false
    }
    $probeTimeout = if ($env:LAN_PEER_PROBE_TIMEOUT) { $env:LAN_PEER_PROBE_TIMEOUT } else { '2' }
    $statusTimeout = if ($env:LAN_PEER_STATUS_TIMEOUT) { $env:LAN_PEER_STATUS_TIMEOUT } else { '3' }
    $wsTimeout = if ($env:LAN_PEER_WS_TIMEOUT) { $env:LAN_PEER_WS_TIMEOUT } else { '2' }
    # Capture stdout/stderr: leaving the call uncaptured leaks the JSON into this
    # function's output stream, so the caller would see a non-empty (truthy)
    # array even when the probe failed.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $UsPython $probe --json @peerPortArgs --timeout $probeTimeout --status-timeout $statusTimeout --ws-timeout $wsTimeout 2>&1
        $probeExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    Topo-WriteProbeOutput 'probe' $out
    if ($probeExit -ne 0) {
        _Warn 'lan-peer' 'peer probe reported failures (Mac peer may need ./start.sh --lan-peer)'
    }
    return ($probeExit -eq 0)
}

function Invoke-LanPeerOutboxFlush {
    <#
    .SYNOPSIS
    Flush queued LAN peer drops via lan_peer_assign.py flush-outbox; warns when drops remain pending.
    #>
    $assign = Join-Path $RepoRoot 'bin\orama-system\skills\hermes-harness\scripts\lan_peer_assign.py'
    if (-not (Test-Path $assign)) {
        _Warn 'lan-peer' "assignment script missing: $assign"
        return
    }
    Sync-ControlPlaneToken
    if ($PtDir) { Set-LauncherPtEnv -Dir $PtDir -RootOnly }
    _Info 'lan-peer' 'flushing queued peer drops ...'
    try {
        $peerPortArgs = @(Get-PeerTlsPortArgs)
    } catch {
        _Warn 'lan-peer' "peer TLS configuration rejected: $($_.Exception.Message)"
        return
    }
    $remapArgs = @(Get-PeerOutboxRemapArgs)
    $httpTimeout = if ($env:LAN_PEER_HTTP_TIMEOUT) { $env:LAN_PEER_HTTP_TIMEOUT } else { '2' }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $flushOut = & $UsPython $assign flush-outbox --peer @peerPortArgs @remapArgs --timeout $httpTimeout 2>&1
        $flushExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    Topo-WriteProbeOutput 'outbox' $flushOut
    if ($flushExit -ne 0) {
        _Warn 'lan-peer' 'queued peer drops remain pending'
    }
}

function Invoke-LanPeerInboxCheck {
    <#
    .SYNOPSIS
    Report whether a drop from the Mac has arrived in the local LAN peer inbox (never fails the launch).
    .DESCRIPTION
    Runs lan_peer_inbox_check.py: local files only, no network. It prints the newest Mac drop with its
    age and integrity result and says whether anything is new since the previous launch. Only an
    integrity failure (a body that does not match its recorded hash) raises a warning.
    #>
    $check = Join-Path $RepoRoot 'bin\orama-system\skills\hermes-harness\scripts\lan_peer_inbox_check.py'
    if (-not (Test-Path $check)) {
        _Warn 'lan-peer' "inbox check script missing: $check"
        return
    }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $checkOut = & $UsPython $check 2>&1
        $checkExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    foreach ($line in @($checkOut)) { _Info 'lan-peer' "inbox: $line" }
    if ($checkExit -ne 0) {
        _Warn 'lan-peer' 'a Mac drop failed its integrity check; do not act on it until it is re-sent'
    }
}

function Invoke-LanPeerSession {
    <#
    .SYNOPSIS
    Record or query LAN peer session state through lan_peer_session.py.
    .PARAMETER LanArgs
    Sub-command and arguments passed to the script.
    .OUTPUTS
    True when the script exits 0 or is missing, false otherwise.
    #>
    param([string[]]$LanArgs)
    $session = Join-Path $RepoRoot 'bin\orama-system\skills\hermes-harness\scripts\lan_peer_session.py'
    if (-not (Test-Path $session)) {
        _Warn 'lan-peer' "session state script missing: $session"
        return $true
    }
    & $UsPython $session @LanArgs | Out-Null
    return [bool]($LASTEXITCODE -eq 0)
}

# ── Hardware policy check ─────────────────────────────────────────────────────
function Invoke-HardwarePolicyCheck {
    <#
    .SYNOPSIS
    List and validate the model-to-hardware affinity policy using PT hardware_policy_cli.py; throws on a non-zero exit.
    #>
    $cli = if ($PtDir) { Join-Path $PtDir 'scripts\hardware_policy_cli.py' } else { $null }
    if ($cli -and (Test-Path $cli)) {
        Write-Host "`n=== Hardware model affinity policy ==="
        $env:PYTHONPATH = $PtDir
        & $PtPython $cli --list
        if ($LASTEXITCODE -ne 0) {
            throw "Hardware policy listing exited $LASTEXITCODE"
        }
        & $PtPython $cli --validate 'qwen3.5-27b-claude-4.6-opus-reasoning-distilled-v2' win
        if ($LASTEXITCODE -ne 0) {
            throw "Hardware policy validation exited $LASTEXITCODE"
        }
    } else {
        _Warn 'policy' "hardware_policy_cli.py not found at: $cli"
    }
}

if ($HardwarePolicy) {
    Invoke-HardwarePolicyCheck
    exit 0
}

# ── Port helpers ──────────────────────────────────────────────────────────────
function Get-PidOnPort {
    <#
    .SYNOPSIS
    Find the PID of the process LISTENING on a TCP port, parsed from netstat.
    .OUTPUTS
    The PID, or null when nothing listens.
    #>
    param([int]$Port)
    try {
        # netstat -ano | findstr :PORT
        $lines = & netstat -ano 2>$null | Select-String (":$($Port)\s")
        foreach ($line in $lines) {
            if ($line -match 'LISTENING\s+(\d+)') {
                return [int]$Matches[1]
            }
        }
    } catch {}
    return $null
}

# True when every LISTENING socket on the port is bound to a loopback address.
# No listener, or an unparsable address, counts as not loopback-only (fail closed).
function Test-PortLoopbackOnly {
    <#
    .SYNOPSIS
    Return true only when the port has at least one listener and every listener is bound to a loopback address (fails closed otherwise).
    #>
    param([int]$Port)
    $seen = 0
    try {
        foreach ($nsLine in @(& netstat -ano 2>$null)) {
            if ("$nsLine" -match '^\s*TCP\s+(\S+):(\d+)\s+\S+\s+LISTENING\s+\d+') {
                $nsAddrText = $Matches[1].Trim('[', ']')
                if ([int]$Matches[2] -ne $Port) { continue }
                $seen++
                $nsAddr = $null
                if (-not [System.Net.IPAddress]::TryParse($nsAddrText, [ref]$nsAddr)) { return $false }
                if (-not [System.Net.IPAddress]::IsLoopback($nsAddr)) { return $false }
            }
        }
    } catch { return $false }
    return ($seen -gt 0)
}

# Life-* helpers: service lifecycle (detached launch, readiness, stop). PS 5.1 safe.
function Life-GetProc {
    <#
    .SYNOPSIS
    Get a process by id.
    .OUTPUTS
    The process object, or null when the id is not positive or the process is gone.
    #>
    param([int]$ProcId)
    if ($ProcId -le 0) { return $null }
    try { return (Get-Process -Id $ProcId -ErrorAction Stop) } catch { return $null }
}

# True when ProcId is alive, its name matches NamePattern and (optionally) its
# command line matches CmdPattern. Never matches on process name alone for kills.
function Life-PidMatches {
    <#
    .SYNOPSIS
    Return true when the process is alive, its name matches NamePattern and, if given, its command line matches CmdPattern.
    Used before any kill so processes are never matched by name alone.
    #>
    param([int]$ProcId, [string]$NamePattern, [string]$CmdPattern = '')
    $p = Life-GetProc $ProcId
    if (-not $p) { return $false }
    if ($p.ProcessName -notmatch $NamePattern) { return $false }
    if ($CmdPattern) {
        try {
            $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$ProcId" -ErrorAction Stop
            if (-not $cim -or -not $cim.CommandLine) { return $false }
            if ($cim.CommandLine -notmatch $CmdPattern) { return $false }
        } catch { return $false }
    }
    return $true
}

function Life-IsPythonPid {
    <#
    .SYNOPSIS
    Return true when the process id belongs to a live python or pythonw process.
    #>
    param([int]$ProcId)
    return (Life-PidMatches $ProcId '^pythonw?[0-9.]*$')
}

function Life-ReadPid {
    <#
    .SYNOPSIS
    Read a PID file.
    .OUTPUTS
    The integer PID, or 0 when the file is missing or not a number.
    #>
    param([string]$PidFile)
    if (-not (Test-Path $PidFile)) { return 0 }
    try {
        $text = (Get-Content -Path $PidFile -Raw -ErrorAction Stop).Trim()
        $n = 0
        if ([int]::TryParse($text, [ref]$n)) { return $n }
    } catch {}
    return 0
}

# Probe host: the specific bind host, else IPv4 loopback by address (the name
# localhost costs ~2 s per attempt on IPv6-first hosts).
function Life-ProbeHost {
    <#
    .SYNOPSIS
    Choose the host used for readiness probes: a specific bind host, else the IPv4 loopback address (not the name localhost, which is slow on IPv6-first hosts).
    #>
    param([string]$BindHost = '')
    if ($BindHost -and $BindHost -ne '0.0.0.0' -and $BindHost -ne '::') { return $BindHost }
    return [System.Net.IPAddress]::Loopback.IPAddressToString
}

function Life-ShowLogTail {
    <#
    .SYNOPSIS
    Print the last lines of a service log to the host, or note that the log does not exist.
    #>
    param([string]$LogFile, [int]$Lines = 30)
    if (Test-Path $LogFile) {
        Write-Host "  --- last $Lines lines of $LogFile ---"
        foreach ($l in @(Get-Content -Path $LogFile -Tail $Lines -Encoding UTF8 -ErrorAction SilentlyContinue)) {
            Write-Host "  | $l"
        }
        Write-Host '  --- end of log ---'
    } else {
        Write-Host "  (no log file at $LogFile)"
    }
}

function Wait-ForPort {
    <#
    .SYNOPSIS
    Wait until a service accepts TCP connections on its port.
    Fails early when the service process exits, and fails on timeout; either way the log tail is shown.
    .PARAMETER ServicePid
    Optional PID of the service, used to detect an early exit.
    .PARAMETER BindHost
    Bind host of the service, used to pick the probe address.
    .OUTPUTS
    True when the port is up, false otherwise.
    #>
    param(
        [int]$Port,
        [string]$Label,
        [int]$MaxSeconds = 75,
        [int]$ServicePid = 0,
        [string]$BindHost = ''
    )
    $probeHost = Life-ProbeHost $BindHost
    $svcLog = Join-Path $LogDir (($Label.ToLower() -replace '\s+', '_') + '.log')
    Write-Host -NoNewline "  waiting for $Label (port $Port)"
    $deadline = (Get-Date).AddSeconds($MaxSeconds)
    while ((Get-Date) -lt $deadline) {
        $tcp = New-Object System.Net.Sockets.TcpClient
        try {
            $conn = $tcp.ConnectAsync($probeHost, $Port)
            if ($conn.Wait(250) -and $tcp.Connected) {
                Write-Host ' UP'
                return $true
            }
        } catch {
        } finally {
            $tcp.Close()
        }
        # Process-exit branch: the service died before opening its port.
        if ($ServicePid -gt 0 -and -not (Life-GetProc $ServicePid)) {
            Write-Host " FAILED - process $ServicePid exited before port $Port was up"
            Life-ShowLogTail $svcLog 30
            return $false
        }
        Write-Host -NoNewline '.'
        Start-Sleep -Milliseconds 250
    }
    Write-Host " TIMEOUT - check $svcLog"
    Life-ShowLogTail $svcLog 30
    return $false
}

function Open-Browser {
    <#
    .SYNOPSIS
    Open a URL in the default browser; a failure is logged as a warning only.
    #>
    param([string]$Url)
    try { Start-Process $Url } catch { _Warn 'browser' "Could not open browser: $_" }
}

# ── Portal TLS front end (opt-in: PORTAL_TLS_ENABLED=1/true/yes) ──────────────
# When enabled, the Portal binds loopback only and orchestrator.portal_tls_proxy
# (Perpetua-Tools) is the single LAN-facing listener, on PORTAL_TLS_PORT.
$PortalTlsEnabled = $false
if ($env:PORTAL_TLS_ENABLED) {
    $PortalTlsEnabled = ($env:PORTAL_TLS_ENABLED.Trim().ToLower() -in @('1', 'true', 'yes'))
}
$PortalTlsPort = if ($env:PORTAL_TLS_PORT) { [int]$env:PORTAL_TLS_PORT } else { 8443 }
$PortalTlsListenHost = if ($env:PORTAL_TLS_LISTEN_HOST) { $env:PORTAL_TLS_LISTEN_HOST.Trim() } else { '0.0.0.0' }

# ── --stop ────────────────────────────────────────────────────────────────────
if ($Stop) {
    Write-Host 'Stopping orama-system services...'
    foreach ($port in @($PtPort, $UsPort, $PortalPort)) {
        $listenerPid = Get-PidOnPort $port
        if ($listenerPid) {
            Stop-Process -Id $listenerPid -Force -ErrorAction SilentlyContinue
            Write-Host "  killed PID $listenerPid (port $port)"
        } else {
            Write-Host "  nothing on port $port"
        }
    }
    # PID files written by the detached launcher (never kill by process name).
    if (Test-Path $LogDir) {
        foreach ($pf in @(Get-ChildItem -Path $LogDir -Filter '*.pid' -File -ErrorAction SilentlyContinue)) {
            $recorded = Life-ReadPid $pf.FullName
            $isWatcher = ($pf.BaseName -eq 'lm_link_watch')
            if ($isWatcher) {
                $owned = Life-PidMatches $recorded '^(powershell|pwsh)$' 'lm_link_watch'
            } elseif ($pf.BaseName -eq 'lan_peer_pulse') {
                # LAN peer pulse: command-line match on lan_peer_pulse, never by name.
                $owned = Life-PidMatches $recorded '^pythonw?[0-9.]*$' 'lan_peer_pulse'
            } elseif ($pf.BaseName -eq 'autoresearcher_watch') {
                # AutoResearcher fallback watcher: command-line match on its script, never by name.
                $owned = Life-PidMatches $recorded '^(powershell|pwsh)$' 'cline_autoresearcher_watch'
            } elseif ($pf.BaseName -eq 'portal_tls') {
                # Portal TLS proxy: command-line match on portal_tls_proxy, never by name.
                $owned = Life-PidMatches $recorded '^pythonw?[0-9.]*$' 'portal_tls_proxy'
            } else {
                $owned = Life-PidMatches $recorded '^pythonw?[0-9.]*$' 'uvicorn'
            }
            if ($owned) {
                & taskkill.exe /PID $recorded /T /F 2>$null | Out-Null
                Write-Host "  killed PID $recorded ($($pf.BaseName) from $($pf.Name))"
            } elseif ($recorded -gt 0) {
                Write-Host "  $($pf.Name): PID $recorded is not a matching process (already stopped or reused); not killed"
            }
            Remove-Item -Path $pf.FullName -Force -ErrorAction SilentlyContinue
        }
    }
    exit 0
}

# ── --fleet-status ───────────────────────────────────────────────────────────
$script:FleetStatusExitCode = 1

function Show-FleetStatus {
    <#
    .SYNOPSIS
    Print the fleet topology via orama_system.display_fleet_status as text or JSON.
    Sets script:FleetStatusExitCode from the Python exit code (it stays 1 when the source is missing or an error occurs).
    .PARAMETER Format
    text or json.
    #>
    param([string]$Format = 'text')
    try {
        $py = Get-BestPython $RepoRoot
        $src = Join-Path $RepoRoot 'src'
        if (-not (Test-Path $src)) {
            Write-Host 'Error: orama-system source not found'
            return
        }
        $pyCode = @"
import sys
from orama_system.display_fleet_status import load_fleet_topology, format_json, format_text
status = load_fleet_topology()
if '$Format' == 'json':
    print(format_json(status))
else:
    print(format_text(status))
"@
        $env:PYTHONPATH = "$src$([IO.Path]::PathSeparator)$env:PYTHONPATH"
        & $py -c $pyCode
        $script:FleetStatusExitCode = $LASTEXITCODE
    } catch {
        Write-Host "Error displaying fleet status: $_"
        $script:FleetStatusExitCode = 1
    }
}

if ($FleetStatus) {
    Show-FleetStatus -Format $FleetStatusFormat
    exit $script:FleetStatusExitCode
}

# ── --status ──────────────────────────────────────────────────────────────────
if ($Status) {
    Write-Host '── service status ────────────────────────────────────────────────────'
    foreach ($entry in @(
        @{Name='PT';     Port=$PtPort},
        @{Name='orama';  Port=$UsPort},
        @{Name='Portal'; Port=$PortalPort}
    ) + $(if ($PortalTlsEnabled -or (Test-Path (Join-Path $LogDir 'portal_tls.pid'))) { @(@{Name='Portal TLS'; Port=$PortalTlsPort}) } else { @() })) {
        $listenerPid = Get-PidOnPort $entry.Port
        if ($listenerPid) {
            Write-Host ("  {0,-10} :{1,-5}  ● UP    (PID {2})" -f $entry.Name, $entry.Port, $listenerPid)
        } else {
            Write-Host ("  {0,-10} :{1,-5}  ○ DOWN" -f $entry.Name, $entry.Port)
        }
    }
    Invoke-HardwarePolicyCheck
    Write-Host ''
    exit 0
}

# ── LAN discovery (always fresh before IP resolution) ─────────────────────────
# ── Topology helpers (Topo- prefix) ───────────────────────────────────────────
# Loopback by address object, never by name: resolving 'localhost' tries the
# IPv6 loopback first and costs ~2 s per probe when nothing listens there.
$TopoLoopback = [System.Net.IPAddress]::Loopback.IPAddressToString

function Topo-GetLocalIPv4 {
    <#
    .SYNOPSIS
    Return every IPv4 address bound to this machine.
    #>
    # Every IPv4 address bound on this machine.
    try {
        return @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Select-Object -ExpandProperty IPAddress)
    } catch {
        try {
            return @([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
                Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork } |
                ForEach-Object { $_.IPAddressToString })
        } catch { return @() }
    }
}

function Topo-GetDefaultRouteIp {
    <#
    .SYNOPSIS
    Return the IPv4 address used for the default route, or empty.
    #>
    # IPv4 of the interface that owns the lowest-metric default route.
    try {
        $route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction Stop |
            Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
        $addr = Get-NetIPAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction Stop |
            Select-Object -First 1
        $ipText = [string]$addr.IPAddress
        if ($ipText) { return $ipText }
        return 'localhost'
    } catch { return 'localhost' }
}

function Topo-GetVersion {
    <#
    .SYNOPSIS
    Return the orama-system version read from the version module.
    #>
    # Single source of truth is src/orama_system/_version.py (pyproject.toml
    # reads it dynamically); pyproject.toml is the fallback.
    $candidates = @(
        @{ Path = (Join-Path $RepoRoot 'src\orama_system\_version.py'); Pattern = '(?m)^__version__\s*=\s*["'']([^"'']+)["'']' },
        @{ Path = (Join-Path $RepoRoot 'pyproject.toml');               Pattern = '(?m)^version\s*=\s*"([^"]+)"' }
    )
    foreach ($c in $candidates) {
        if (-not (Test-Path $c.Path)) { continue }
        try {
            $m = [regex]::Match((Get-Content $c.Path -Raw -Encoding UTF8), $c.Pattern)
            if ($m.Success) { return $m.Groups[1].Value }
        } catch {}
    }
    return 'unknown'
}

function Topo-IsKnownIp([string]$ip) {
    <#
    .SYNOPSIS
    True when the value is a concrete, resolvable peer address.
    #>
    return [bool]($ip -and $ip -notin @('unknown', 'unresolved', 'localhost', $TopoLoopback))
}

function Test-LmStudioUp([string]$ip) {
    <#
    .SYNOPSIS
    Probe LM Studio on the given host with a 5 s timeout; returns bool.
    #>
    if (-not $ip) { return $false }
    # Local checks use the loopback address object (8 ms) not 'localhost' (~2 s);
    # 5 s timeout matches the other LM Studio check in this script.
    $probeHost = if ($ip -in @('localhost', $TopoLoopback)) { $TopoLoopback } else { $ip }
    $url = "http://${probeHost}:1234/v1/models"
    try {
        $resp = Invoke-WebRequest -Uri $url -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
        return ($resp.StatusCode -eq 200)
    } catch { return $false }
}

function Set-OllamaOneModelLimits {
    <#
    .SYNOPSIS
        Keeps Ollama to one loaded model on this machine.
    .DESCRIPTION
        Sets the limits for this process and for the user account, so they survive a reboot. An Ollama that is
        already running picks them up only after it is quit and reopened; nothing is restarted here.
    #>
    $limits = [ordered]@{ OLLAMA_MAX_LOADED_MODELS = '1'; OLLAMA_NUM_PARALLEL = '1'; OLLAMA_KEEP_ALIVE = '5m' }
    foreach ($name in $limits.Keys) {
        [Environment]::SetEnvironmentVariable($name, $limits[$name], 'Process')
        if ([Environment]::GetEnvironmentVariable($name, 'User') -ne $limits[$name]) {
            [Environment]::SetEnvironmentVariable($name, $limits[$name], 'User')
        }
    }
    # Saved account values do not show what a running Ollama started with, so warn whenever one is running.
    if (Get-Process -Name 'ollama*' -ErrorAction SilentlyContinue) {
        Write-Warning 'Ollama is running and may predate the one-model limit: quit and reopen it if unsure.'
    }
}

function Invoke-DiscoverEndpoints {
    <#
    .SYNOPSIS
    Run discover.py --force to refresh LAN topology state; a missing script or a failure is only a warning.
    #>
    $scripts = @(
        (Join-Path $RepoRoot 'scripts\discover.py'),
        (Join-Path $HOME '.openclaw\scripts\discover.py')
    )
    $discover = $scripts | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $discover) {
        _Warn 'ip' 'discover.py not found — skipping live LAN probe'
        return
    }
    if ($PtDir) {
        Set-LauncherPtEnv -Dir $PtDir
    }
    _Info 'ip' "Probing LAN topology ($([IO.Path]::GetFileName($discover)) --force)..."
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $discoverOutput = & $UsPython $discover --force 2>&1
    $discoverExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    $discoverOutput | ForEach-Object { "  [discover] $_" } |
        Tee-Object -FilePath (Join-Path $LogDir "startup-$(Get-Date -Format yyyyMMdd).log") -Append
    if ($discoverExit -ne 0) {
        _Warn 'ip' "discover.py exited $discoverExit — continuing with discovery state / env"
    } else {
        _Info 'ip' 'LAN probe complete'
    }
}

function Resolve-MacLanIp {
    <#
    .SYNOPSIS
    Resolve the Mac peer LAN address from MAC_IP or the Mac endpoint variables, then last_discovery.json, then openclaw.json.
    Loopback and localhost values are ignored and there is no hard-coded fallback.
    .OUTPUTS
    A hashtable with Ip (or the word unresolved) and Source.
    #>
    # Prefer a current MAC_IP / endpoint hint over a cached reachable flag.
    # last_discovery.json is only used when no env hint is set. Never use a
    # gateway .110 heuristic.
    $macIp = $null
    $source = 'unset'

    foreach ($var in @('MAC_IP', 'LM_STUDIO_MAC_ENDPOINT', 'OLLAMA_MAC_ENDPOINT')) {
        $raw = [Environment]::GetEnvironmentVariable($var, 'Process')
        if (-not $raw) { continue }
        if ($var -eq 'MAC_IP') {
            $macIp = $raw.Trim()
        } else {
            try { $macIp = ([uri]$raw.Trim()).Host } catch { continue }
        }
        if ($macIp -and $macIp -notin @('localhost', $TopoLoopback)) {
            $source = $var
            break
        }
        $macIp = $null
    }

    if (-not $macIp) {
        $statePath = Join-Path $HOME '.openclaw\state\last_discovery.json'
        if (Test-Path $statePath) {
            try {
                $state = Get-Content $statePath -Raw | ConvertFrom-Json
                $candidate = $state.endpoints.mac.ip
                if ($candidate -and $candidate -notin @('', 'localhost', $TopoLoopback)) {
                    $macIp = $candidate
                    $source = 'last_discovery.json'
                }
            } catch {}
        }
    }

    if (-not $macIp) {
        $OcJson = Join-Path $HOME '.openclaw\openclaw.json'
        if (Test-Path $OcJson) {
            try {
                $json = Get-Content $OcJson -Raw | ConvertFrom-Json
                $url  = $json.models.providers.'lmstudio-mac'.baseUrl
                if ($url) {
                    $hostFromUrl = ([uri]$url).Host
                    if ($hostFromUrl -notin @('', 'localhost', $TopoLoopback)) {
                        $macIp = $hostFromUrl
                        $source = 'openclaw.json'
                    }
                }
            } catch {}
        }
    }

    if (-not $macIp) {
        _Warn 'ip' 'Mac LAN IP unknown — run discover.py --force or set MAC_IP (no stale .110 fallback)'
        $macIp = 'unresolved'
        $source = 'none'
    }

    return @{ Ip = $macIp; Source = $source }
}

# ── Dual Windows node detection (RTX 3080 + RTX 5080) ────────────────────────
# This machine is ONE Win node; detect the SIBLING Win node on the LAN.
# Runs BEFORE Invoke-DiscoverEndpoints so discover.py inherits WIN_3080_IP /
# WIN_5080_IP / WIN_IP from the environment.
# Reads PT config/devices.yml for both node IPs and identifies which is local by
# comparing against ALL local IPv4 addresses. Probes only a KNOWN sibling IP on
# port 1234; an unknown sibling is reported 'unknown' and never probed.
# Exports WIN_3080_IP, WIN_5080_IP, WIN_NODES, WIN_SIBLING_IP.
# Coordinated with start.sh dual-node detection (same env vars).
#
# Priority for each node IP:
#   1. Explicit env var (WIN_3080_IP / WIN_5080_IP) — user override
#   2. PT config/devices.yml (win-rtx3080.lan_ip / win-rtx5080.lan_ip)
# Idempotent: read-only HTTP probes, no state mutation, safe to re-run.
# A pre-set WIN_IP is trusted only when it is on a local interface; a stale one
# (from .env.local or a previous run in this console) is warned about and replaced.
$TopoLocalIps = @(Topo-GetLocalIPv4)
# WIN_IP is an operator hint for the Windows-facing address, NOT proof of
# locality: it must never be added to $TopoLocalIps (a stale or sibling value
# would make the sibling look local). Local identity comes from interfaces only.
if ($env:WIN_IP -and $env:WIN_IP -notin $TopoLocalIps) {
    _Warn 'dual-win' "WIN_IP=$($env:WIN_IP) is not on any local interface - stale; using the default-route address instead"
    $env:WIN_IP = Topo-GetDefaultRouteIp
} elseif (-not $env:WIN_IP) {
    $env:WIN_IP = Topo-GetDefaultRouteIp
}

$Win3080Ip = $env:WIN_3080_IP
$Win5080Ip = $env:WIN_5080_IP

# Read devices.yml from PtDir
if ($PtDir) {
    $DevicesYaml = Join-Path $PtDir 'config\devices.yml'
    if (Test-Path $DevicesYaml) {
        try {
            $yamlText = Get-Content $DevicesYaml -Raw -Encoding UTF8
            $currentId = ""
            foreach ($line in ($yamlText -split "`n")) {
                if ($line -match '^\s+-\s+id:\s*"?([A-Za-z0-9_.-]+)"?') {
                    $currentId = $Matches[1]
                }
                elseif ($line -match '^\s+lan_ip:\s*"([^"]*)"' -and $currentId) {
                    $ip = $Matches[1]
                    if ($currentId -eq 'win-rtx3080' -and -not $Win3080Ip) { $Win3080Ip = $ip }
                    elseif ($currentId -eq 'win-rtx5080' -and -not $Win5080Ip) { $Win5080Ip = $ip }
                }
            }
        } catch {
            _Warn 'dual-win' "Failed to parse devices.yml: $($_.Exception.Message)"
        }
    }
}

# A configured IP is "local" when it is on any local interface (or the loopback name).
function Topo-IsLocalIp([string]$ip) {
    <#
    .SYNOPSIS
    True when the address belongs to this machine (interfaces or loopback only).
    #>
    if (-not $ip) { return $false }
    return [bool]($ip -in $TopoLocalIps -or $ip -in @('localhost', $TopoLoopback))
}

$LocalIs3080 = $false
$LocalIs5080 = $false
if (Topo-IsLocalIp $Win3080Ip) { $LocalIs3080 = $true }
elseif (Topo-IsLocalIp $Win5080Ip) { $LocalIs5080 = $true }
else {
    # Neither configured IP is on this machine: assume the 3080 and say so.
    $LocalIs3080 = $true
    if ($Win3080Ip -or $Win5080Ip) {
        _Warn 'dual-win' "Configured node IPs (3080=$Win3080Ip 5080=$Win5080Ip) match no local address - config is stale; assuming this machine is the RTX 3080 (WIN_IP=$($env:WIN_IP))"
    } else {
        _Warn 'dual-win' "No Win node IPs configured; assuming this machine is the RTX 3080 (WIN_IP=$($env:WIN_IP))"
    }
    if (Topo-IsKnownIp $env:WIN_IP) { $Win3080Ip = $env:WIN_IP }
}

# Sibling is the OTHER node; unknown when empty or identical to a local address.
$WinSiblingIp = if ($LocalIs3080) { $Win5080Ip } else { $Win3080Ip }
if (-not (Topo-IsKnownIp $WinSiblingIp) -or (Topo-IsLocalIp $WinSiblingIp)) {
    $WinSiblingIp = 'unknown'
    if ($LocalIs3080) { $Win5080Ip = '' } else { $Win3080Ip = '' }
}

# Probe: local node via loopback, sibling only when its IP is known.
$Win3080Up = $false
$Win5080Up = $false
if ($LocalIs3080) { $Win3080Up = Test-LmStudioUp 'localhost' } elseif (Topo-IsKnownIp $Win3080Ip) { $Win3080Up = Test-LmStudioUp $Win3080Ip }
if ($LocalIs5080) { $Win5080Up = Test-LmStudioUp 'localhost' } elseif (Topo-IsKnownIp $Win5080Ip) { $Win5080Up = Test-LmStudioUp $Win5080Ip }
$WinNodes = 0; if ($Win3080Up) { $WinNodes++ }; if ($Win5080Up) { $WinNodes++ }

# Export for child processes and hardware routing (before discovery runs)
$env:WIN_3080_IP = $Win3080Ip
$env:WIN_5080_IP = $Win5080Ip
$env:WIN_NODES   = "$WinNodes"
$env:WIN_SIBLING_IP = if ($WinSiblingIp -eq 'unknown') { '' } else { $WinSiblingIp }
$env:LM_STUDIO_WIN_3080_ENDPOINTS = if ($Win3080Ip) { "http://${Win3080Ip}:1234" } else { '' }
$env:LM_STUDIO_WIN_5080_ENDPOINTS = if ($Win5080Ip) { "http://${Win5080Ip}:1234" } else { '' }
# Peer endpoint: keep an explicit remote override; replace a loopback
# placeholder (it points at THIS machine) with the sibling when known; leave it
# unset when the sibling is unknown so the orchestrator skips the probe rather
# than probing this machine.
$WinPeerIsLoopback = $env:WIN_PEER_ENDPOINT -and ($env:WIN_PEER_ENDPOINT -match '^(?:https?://)?(?:localhost|127\.\d+\.\d+\.\d+|\[?::1\]?)(?::\d+)?/?$')
if (-not $env:WIN_PEER_ENDPOINT -or $WinPeerIsLoopback) {
    $env:WIN_PEER_ENDPOINT = if (Topo-IsKnownIp $WinSiblingIp) { "${WinSiblingIp}:1234" } else { '' }
}

Invoke-DiscoverEndpoints
$MacResolved = Resolve-MacLanIp
$MacIp    = $MacResolved.Ip
$IpSource = $MacResolved.Source

# ── One loaded model per machine, restored on every launch ────────────────────
Set-OllamaOneModelLimits

# ── Export env vars for child processes ───────────────────────────────────────
if ($MacIp -and $MacIp -notin @('unresolved', 'localhost', $TopoLoopback)) {
    $env:MAC_IP = $MacIp
}
$env:OLLAMA_MAC_ENDPOINT       = if ($env:OLLAMA_MAC_ENDPOINT)       { $env:OLLAMA_MAC_ENDPOINT }       elseif ($MacIp -notin @('unresolved','localhost',$TopoLoopback)) { "http://${MacIp}:11434" } else { 'http://localhost:11434' }
$env:OLLAMA_WINDOWS_ENDPOINT   = if ($env:OLLAMA_WINDOWS_ENDPOINT)   { $env:OLLAMA_WINDOWS_ENDPOINT }   else { 'http://localhost:11434' }
$env:LM_STUDIO_MAC_ENDPOINT    = if ($env:LM_STUDIO_MAC_ENDPOINT)    { $env:LM_STUDIO_MAC_ENDPOINT }    elseif ($MacIp -notin @('unresolved','localhost',$TopoLoopback)) { "http://${MacIp}:1234" } else { 'http://localhost:1234' }
$env:LM_STUDIO_WIN_ENDPOINTS   = if ($env:LM_STUDIO_WIN_ENDPOINTS)   { $env:LM_STUDIO_WIN_ENDPOINTS }   else { "http://$($env:WIN_IP):1234" }
# WIN_PEER_ENDPOINT - consumed by the dual-path orchestrator peer probe
# (set above, before discovery: sibling node when known, else empty = no probe).
$env:WIN_LM_STUDIO_HOST        = if ($env:WIN_LM_STUDIO_HOST)        { $env:WIN_LM_STUDIO_HOST }        else { 'localhost' }
$env:WINDOWS_IP                = $env:WIN_IP

if ($WinNodes -ge 2) {
    _Info 'gpu' "Dual Win nodes detected: 3080=$Win3080Ip  5080=$Win5080Ip  ($WinNodes UP, sibling=$WinSiblingIp)"
} else {
    $Win3080Shown = if ($Win3080Ip) { $Win3080Ip } else { 'unknown' }
    $Win5080Shown = if ($Win5080Ip) { $Win5080Ip } else { 'unknown' }
    _Info 'gpu' "Win nodes: 3080=$Win3080Shown  5080=$Win5080Shown  ($WinNodes UP, sibling=$WinSiblingIp)"
}

_Info 'ip' "Mac LMS endpoint: ${MacIp}:1234 (source: $IpSource)"

_Info 'env' 'Endpoints exported'

# ── Banner ────────────────────────────────────────────────────────────────────
$TopoVersion = Topo-GetVersion
$TopoTitle   = "orama-system  v$TopoVersion  (Windows)"
Write-Host ''
Write-Host '╔══════════════════════════════════════════════════════════════════╗'
Write-Host ("║  {0}║" -f $TopoTitle.PadRight(64))
Write-Host '║  ὅραμα — vision/revelation · Layer 3 orchestration/meta-intel   ║'
Write-Host '╠══════════════════════════════════════════════════════════════════╣'
Write-Host ("║  Mac  {0,-9}  LM Studio expected on port 1234              ║" -f ($MacIp + ':'))
$Win3080Label = if ($LocalIs3080) { 'localhost' } elseif ($Win3080Ip) { $Win3080Ip } else { 'unknown' }
$Win5080Label = if ($LocalIs5080) { 'localhost' } elseif ($Win5080Ip) { $Win5080Ip } else { 'unknown' }
$Win3080Mark  = if ($Win3080Up) { '✓' } else { '✗' }
$Win5080Mark  = if ($Win5080Up) { '✓' } else { '✗' }
$Win3080Desc  = 'RTX 3080 · qwen3.5-27b' + $(if ($LocalIs3080) { ' (this machine)' } else { '' })
$Win5080Desc  = 'RTX 5080 · gemma-4-26b (nvfp4)' + $(if ($LocalIs5080) { ' (this machine)' } else { '' })
Write-Host ("║  Win {0}  {1,-9}  {2}║" -f $Win3080Mark, $Win3080Label, $Win3080Desc.PadRight(46))
Write-Host ("║  Win {0}  {1,-9}  {2}║" -f $Win5080Mark, $Win5080Label, $Win5080Desc.PadRight(46))
Write-Host ('╠══════════════════════════════════════════════════════════════════╣')
Write-Host ("║  PT   port $PtPort     orama port $UsPort     Portal port $PortalPort                      ║")
Write-Host '╚══════════════════════════════════════════════════════════════════╝'
Write-Host ''

# ── Helper: start a service as a detached background process ──────────────────
# scripts\lib\spawn_detached.py starts the child detached (own process group, no
# console, outside the launcher's job), appends stdout+stderr to the log and
# writes the PID file, then exits. The service therefore keeps running and keeps
# logging after this launcher exits. Secrets are inherited via the environment,
# never put on a command line.
$LifeSpawnScript = Join-Path $RepoRoot 'scripts\lib\spawn_detached.py'

# Returns the child PID (int), or 0 when the launcher failed.
function Life-Spawn {
    <#
    .SYNOPSIS
    Start a command detached through scripts\lib\spawn_detached.py, which logs to LogFile and writes PidFile.
    EnvExtra entries are passed as --env arguments.
    .OUTPUTS
    The child PID, or 0 when the launcher failed.
    #>
    param(
        [string]$LogFile,
        [string]$PidFile,
        [string]$WorkDir,
        [string[]]$Cmd,
        [hashtable]$EnvExtra = @{}
    )
    $spawnArgs = @($LifeSpawnScript, $LogFile, $PidFile, $WorkDir)
    foreach ($kv in $EnvExtra.GetEnumerator()) {
        $spawnArgs += '--env'
        $spawnArgs += ('{0}={1}' -f $kv.Key, $kv.Value)
    }
    $spawnArgs += '--'
    $spawnArgs += $Cmd
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = @(& $UsPython @spawnArgs 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($out -contains 'breakaway=unavailable') {
        Write-Host '  WARNING: job breakaway refused; this service stays in the launcher job and stops when that job closes if the job kills its processes on close'
    }
    $n = 0
    if ($code -eq 0 -and $out.Count -gt 0 -and [int]::TryParse($out[$out.Count - 1].Trim(), [ref]$n)) {
        return $n
    }
    Write-Host "  spawn failed (exit $code): $($out -join ' ')"
    return 0
}

function Start-OramaService {
    <#
    .SYNOPSIS
    Start one service unless its port is already served.
    Reuses a python listener, refuses to start over a non-python listener, rotates the previous log to .prev, then spawns detached.
    .OUTPUTS
    An object with Name, Port, Pid, Started and Failed.
    #>
    param(
        [string]$Name,
        [int]$Port,
        [string]$WorkDir,
        [string[]]$Cmd,
        [hashtable]$EnvExtra = @{}
    )
    $slug    = ($Name.ToLower() -replace '\s+', '_')
    $logFile = Join-Path $LogDir "$slug.log"
    $pidFile = Join-Path $LogDir "$slug.pid"
    $null    = New-Item -ItemType Directory -Force -Path $LogDir

    $owner = Get-PidOnPort $Port
    if ($owner) {
        if (Life-IsPythonPid ([int]$owner)) {
            Write-Host "  $Name  port $Port already running (python PID $owner)"
            return [pscustomobject]@{ Name = $Name; Port = $Port; Pid = [int]$owner; Started = $false; Failed = $false }
        }
        $ownerProc = Life-GetProc ([int]$owner)
        $ownerName = if ($ownerProc) { $ownerProc.ProcessName } else { 'unknown' }
        Write-Host "  $Name  port $Port is held by a non-python process ($ownerName, PID $owner); not starting"
        return [pscustomobject]@{ Name = $Name; Port = $Port; Pid = 0; Started = $false; Failed = $true }
    }

    # Port is free: keep the previous log instead of truncating or interleaving.
    if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 0)) {
        try { Move-Item -Path $logFile -Destination "$logFile.prev" -Force -ErrorAction Stop } catch {}
    }
    Write-Host "  $Name  starting -> $logFile"
    $svcPid = Life-Spawn -LogFile $logFile -PidFile $pidFile -WorkDir $WorkDir -Cmd $Cmd -EnvExtra $EnvExtra
    if ($svcPid -le 0) {
        return [pscustomobject]@{ Name = $Name; Port = $Port; Pid = 0; Started = $false; Failed = $true }
    }
    return [pscustomobject]@{ Name = $Name; Port = $Port; Pid = $svcPid; Started = $true; Failed = $false }
}

# Wait for a started service and return its summary row.
function Life-Settle {
    <#
    .SYNOPSIS
    Wait for a service returned by Start-OramaService and build its summary row.
    .OUTPUTS
    An object with Name, Port, State (UP or FAILED) and Detail.
    #>
    param($Svc, [string]$BindHost)
    if ($Svc.Failed) {
        return [pscustomobject]@{ Name = $Svc.Name; Port = $Svc.Port; State = 'FAILED'; Detail = 'could not start' }
    }
    if (-not $Svc.Started) {
        return [pscustomobject]@{ Name = $Svc.Name; Port = $Svc.Port; State = 'UP'; Detail = "already running (PID $($Svc.Pid))" }
    }
    $up = Wait-ForPort $Svc.Port $Svc.Name 75 $Svc.Pid $BindHost
    if ($up) {
        return [pscustomobject]@{ Name = $Svc.Name; Port = $Svc.Port; State = 'UP'; Detail = "started (PID $($Svc.Pid))" }
    }
    return [pscustomobject]@{ Name = $Svc.Name; Port = $Svc.Port; State = 'FAILED'; Detail = "not listening (PID $($Svc.Pid))" }
}

# Ensure partner CLI paths are present in this process without requiring User PATH registry access.
# Placed after all read-only/lifecycle handlers so --stop, --status, --list, etc.
# do not mutate PATH or leak script-scope variables.
if (Test-Path "$RepoRoot\platform\windows\ensure-partner-cli-paths.ps1") {
    & "$RepoRoot\platform\windows\ensure-partner-cli-paths.ps1" -SessionOnly
}

# Restart only owned Portal processes; never disturb PT or orama.
if ($RestartPortal) {
    Write-Host 'Restarting Portal (PT and orama keep running)...'
    foreach ($service in @(
        @{ Name = 'portal'; Pattern = 'uvicorn' },
        @{ Name = 'portal_tls'; Pattern = 'portal_tls_proxy' }
    )) {
        $pidFile = Join-Path $LogDir ($service.Name + '.pid')
        $recorded = Life-ReadPid $pidFile
        if ($recorded -gt 0 -and (Life-PidMatches $recorded '^pythonw?[0-9.]*$' $service.Pattern)) {
            & taskkill.exe /PID $recorded /T /F 2>$null | Out-Null
            Write-Host "  stopped $($service.Name) PID $recorded"
        } elseif ($recorded -gt 0) {
            Write-Host "  $($service.Name) PID record is stale or mismatched; process not killed"
        }
        if (Test-Path $pidFile) { Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue }
    }
    foreach ($restartPort in @($PortalPort, $PortalTlsPort)) {
        $deadline = (Get-Date).AddSeconds(10)
        while ((Get-Date) -lt $deadline -and (Get-PidOnPort $restartPort)) {
            Start-Sleep -Milliseconds 250
        }
        if (Get-PidOnPort $restartPort) {
            Write-Host "  port $restartPort remains occupied; normal startup will report its state"
        }
    }
}

# ── 1. Perpetua-Tools ─────────────────────────────────────────────────────────
$LifeResults = @()
$TlsSelfCheckLines = @()
$TlsSelfCheckNotice = ''
if ($PtDir -and (Test-Path (Join-Path $PtDir 'orchestrator\fastapi_app.py'))) {
    $svc = Start-OramaService -Name 'PT' -Port $PtPort -WorkDir $PtDir `
        -Cmd @($PtPython, '-m', 'uvicorn', 'orchestrator.fastapi_app:app',
               '--host', $PtHost, '--port', $PtPort.ToString()) `
        -EnvExtra @{ PYTHONPATH = "$PtDir\src;$PtDir" }
    $LifeResults += Life-Settle $svc $PtHost
} elseif ($PtDir) {
    Write-Host "  PT   FAILED (orchestrator\fastapi_app.py missing under: $PtDir)"
    $LifeResults += [pscustomobject]@{ Name = 'PT'; Port = $PtPort; State = 'FAILED'; Detail = 'PT directory resolved but fastapi_app.py missing' }
} else {
    Write-Host '  PT   skipped (Perpetua-Tools directory not found)'
    $LifeResults += [pscustomobject]@{ Name = 'PT'; Port = $PtPort; State = 'SKIPPED'; Detail = 'PT directory not found' }
}

# ── 2. orama reasoning engine ─────────────────────────────────────────────────
$oramaPyPath = "$RepoRoot\src;$RepoRoot"
$svc = Start-OramaService -Name 'orama' -Port $UsPort -WorkDir $RepoRoot `
    -Cmd @($UsPython, '-m', 'uvicorn', 'orama_system.api_server:app',
           '--host', $UsHost, '--port', $UsPort.ToString()) `
    -EnvExtra @{ PYTHONPATH = $oramaPyPath }
$LifeResults += Life-Settle $svc $UsHost

# ── 3. Portal ─────────────────────────────────────────────────────────────────
if ($PortalTlsEnabled) {
    # The proxy is the only LAN-facing listener: force the Portal onto loopback
    # regardless of PORTAL_BIND_LAN / PORTAL_HOST.
    $PortalHost = [System.Net.IPAddress]::Loopback.IPAddressToString
    Write-Host "  Portal TLS enabled: Portal binds loopback only; TLS front end on port $PortalTlsPort"
    if (-not (Test-PortLoopbackOnly $PortalPort)) {
        $portalOwner = Get-PidOnPort $PortalPort
        if ($portalOwner -and (Life-PidMatches ([int]$portalOwner) '^pythonw?[0-9.]*$' 'portal_server')) {
            Write-Host "  Portal on port $PortalPort is plain HTTP on the LAN; restarting it on loopback before the TLS front end"
            Stop-Process -Id ([int]$portalOwner) -Force -ErrorAction SilentlyContinue
            $portalFreeBy = (Get-Date).AddSeconds(10)
            while ((Get-Date) -lt $portalFreeBy -and (Get-PidOnPort $PortalPort)) {
                Start-Sleep -Milliseconds 250
            }
            $portalPidFile = Join-Path $LogDir 'portal.pid'
            if (Test-Path $portalPidFile) { Remove-Item -LiteralPath $portalPidFile -Force -ErrorAction SilentlyContinue }
        }
    }
}
$svc = Start-OramaService -Name 'Portal' -Port $PortalPort -WorkDir $RepoRoot `
    -Cmd @($UsPython, '-m', 'uvicorn', 'orama_system.portal_server:app',
           '--host', $PortalHost, '--port', $PortalPort.ToString()) `
    -EnvExtra @{ PYTHONPATH = $oramaPyPath }
$portalRow = Life-Settle $svc $PortalHost
$PortalLoopbackOk = $true
$PortalTlsReused = $false
if ($PortalTlsEnabled -and $portalRow.State -eq 'UP') {
    # A reused Portal keeps whatever bind it was started with. The TLS proxy must
    # never sit in front of one that also serves plain HTTP on the LAN.
    $PortalLoopbackOk = Test-PortLoopbackOnly $PortalPort
    if (-not $PortalLoopbackOk) {
        Write-Host "  Portal  port $PortalPort is bound to a non-loopback address; not starting the TLS front end"
        $portalRow = [pscustomobject]@{ Name = 'Portal'; Port = $PortalPort; State = 'FAILED'; Detail = 'bound to a non-loopback address; run --stop first' }
    }
}
$LifeResults += $portalRow

# ── 4. Portal TLS front end (only when PORTAL_TLS_ENABLED) ────────────────────
if ($PortalTlsEnabled -and $PortalLoopbackOk) {
    $tlsModule = if ($PtDir) { Join-Path $PtDir 'orchestrator\portal_tls_proxy.py' } else { '' }
    if (-not $PtDir -or -not $PtPython -or -not (Test-Path $tlsModule)) {
        Write-Host "  Portal TLS  FAILED (PORTAL_TLS_ENABLED is set but orchestrator\portal_tls_proxy.py is missing; update Perpetua-Tools)"
        $LifeResults += [pscustomobject]@{ Name = 'Portal TLS'; Port = $PortalTlsPort; State = 'FAILED'; Detail = 'portal_tls_proxy.py missing in PT directory' }
    } else {
        $svc = Start-OramaService -Name 'Portal TLS' -Port $PortalTlsPort -WorkDir $PtDir `
            -Cmd @($PtPython, '-m', 'orchestrator.portal_tls_proxy',
                   '--listen-port', $PortalTlsPort.ToString(),
                   '--upstream-port', $PortalPort.ToString(),
                   '--listen-host', $PortalTlsListenHost) `
            -EnvExtra @{ PYTHONPATH = "$PtDir\src;$PtDir" }
        $tlsRow = Life-Settle $svc $PortalTlsListenHost
        if ($tlsRow.State -eq 'UP' -and -not $svc.Started) { $PortalTlsReused = $true }
        if ($tlsRow.State -eq 'UP') {
            $prevEapCheck = $ErrorActionPreference
            $prevPyPathCheck = $env:PYTHONPATH
            $ErrorActionPreference = 'Continue'
            Push-Location $PtDir
            try {
                $env:PYTHONPATH = "$PtDir\src;$PtDir"
                $TlsSelfCheckLines = @(& $PtPython -m orchestrator.portal_tls_proxy --self-check `
                    --listen-port $PortalTlsPort.ToString() --upstream-port $PortalPort.ToString() 2>&1 |
                    ForEach-Object { "$_" })
                $selfCheckCode = $LASTEXITCODE
            } catch {
                $TlsSelfCheckLines = @("self-check could not run: $($_.Exception.Message)")
                $selfCheckCode = 1
            } finally {
                Pop-Location
                $env:PYTHONPATH = $prevPyPathCheck
                $ErrorActionPreference = $prevEapCheck
            }
            $olderProxy = ($selfCheckCode -eq 2 -and @($TlsSelfCheckLines | Where-Object { $_ -match 'unrecognized arguments' }).Count -gt 0)
            if ($olderProxy) {
                $TlsSelfCheckNotice = 'TLS self-check unavailable; update Perpetua-Tools before treating this endpoint as verified'
            } elseif ($selfCheckCode -ne 0) {
                $failureLine = @($TlsSelfCheckLines | Where-Object { $_ -match '^check_\w+=FAIL' } | Select-Object -First 1)
                $detail = if ($failureLine.Count) { "TLS self-check failed: $($failureLine[0])" } else { "TLS self-check failed (exit $selfCheckCode)" }
                $tlsRow = [pscustomobject]@{ Name = 'Portal TLS'; Port = $PortalTlsPort; State = 'FAILED'; Detail = $detail }
            }
        }
        $LifeResults += $tlsRow
    }
}

# ── Per-service summary; a failed core service fails the launcher ─────────────
Write-Host ''
Write-Host '── service summary ───────────────────────────────────────────────────'
foreach ($r in $LifeResults) {
    Write-Host ('  {0,-10} port {1,-6} {2,-8} {3}' -f $r.Name, $r.Port, $r.State, $r.Detail)
}
foreach ($checkLine in $TlsSelfCheckLines) {
    if ($checkLine -match '^(check_\w+|ca_sha256_file|self_check)=') { Write-Host "  $checkLine" }
}
if ($TlsSelfCheckNotice) { Write-Host "  WARNING: $TlsSelfCheckNotice" -ForegroundColor Yellow }
$LifeFailed = @($LifeResults | Where-Object { $_.State -eq 'FAILED' })
if ($LifeFailed.Count -gt 0) {
    Write-Host ("  {0} core service(s) failed: {1}" -f $LifeFailed.Count, (($LifeFailed | ForEach-Object { $_.Name }) -join ', '))
    Write-Host ("  Logs  : {0}\" -f $LogDir)
    Write-Host '────────────────────────────────────────────────────────────────────'
    exit 1
}

# ── Ready ─────────────────────────────────────────────────────────────────────
Write-Host '── services ready ────────────────────────────────────────────────────'
Write-Host ("  ●  PT      http://localhost:{0}/health" -f $PtPort)
Write-Host ("  ●  orama   http://localhost:{0}/health" -f $UsPort)
Write-Host ("  ●  Portal  {0}" -f $PortalUrl)
Write-Host ("  ○  JSON    {0}/api/status" -f $PortalUrl)
if ($PortalTlsEnabled -and $PortalLoopbackOk) {
    # Fingerprint lines come from the proxy itself (ca_sha256_der=, ca_sha256_file=, ca_public_path=).
    $tlsCaDer = ''
    $tlsCaSha = ''
    $tlsCaPath = ''
    $prevEapFp = $ErrorActionPreference
    $prevPyPath = $env:PYTHONPATH
    $ErrorActionPreference = 'Continue'
    Push-Location $PtDir
    try {
        $env:PYTHONPATH = "$PtDir\src;$PtDir"
        $fpOut = @(& $PtPython -m orchestrator.portal_tls_proxy --print-fingerprint 2>&1 | ForEach-Object { "$_" })
        foreach ($fpLine in $fpOut) {
            if ($fpLine -match '^ca_sha256_der=(.+)$')   { $tlsCaDer  = $Matches[1].Trim() }
            if ($fpLine -match '^ca_sha256_file=(.+)$')  { $tlsCaSha  = $Matches[1].Trim() }
            if ($fpLine -match '^ca_public_path=(.+)$')  { $tlsCaPath = $Matches[1].Trim() }
        }
    } finally {
        Pop-Location
        $env:PYTHONPATH = $prevPyPath
        $ErrorActionPreference = $prevEapFp
    }
    Write-Host ("  ●  Portal TLS  https://localhost:{0}  (LAN-facing; Portal itself is loopback-only)" -f $PortalTlsPort)
    if ($PortalTlsReused) {
        Write-Host '     NOTE: the TLS front end was already running; the fingerprint below reflects the'
        Write-Host '     current PORTAL_TLS_STATE_DIR. If it was started with another state dir, compare'
        Write-Host '     with ca_sha256_file= in .logs\portal_tls.log, or run --stop and relaunch.'
    }
    if ($tlsCaSha -and $tlsCaPath) {
        Write-Host ("     CA public cert : {0}" -f $tlsCaPath)
        if ($tlsCaDer) {
            Write-Host ("     CA fingerprint : {0}   <- give THIS to the peer operator to pin" -f $tlsCaDer)
            Write-Host '                      (SHA-256 of the certificate itself; the peer checks it with'
            Write-Host '                      openssl x509 -noout -fingerprint -sha256, whatever the line endings)'
        }
        Write-Host ("     CA file SHA-256: {0}   (exact PEM file bytes only; changes if the file is pasted or re-saved)" -f $tlsCaSha)
        Write-Host '     Send the CA public cert to the peer, then compare the fingerprint through a'
        Write-Host '     separate channel (voice, chat) before the peer trusts it. Never send a private key.'
    } else {
        Write-Host '     WARNING: could not read the CA fingerprint from --print-fingerprint output:'
        foreach ($fpLine in $fpOut) { Write-Host "       | $fpLine" }
    }
}
Write-Host ''
Write-Host ("  Logs  : {0}\" -f $LogDir)
Write-Host '  Stop  : .\platform\windows\start.ps1 --stop'
Write-Host '  LAN   : .\platform\windows\start.ps1 --lan-peer'
Write-Host '────────────────────────────────────────────────────────────────────'
Write-Host ''

# ── Verify model fallback tiers on startup (report the real result) ───────────
Write-Host '── model fallback chain ────────────────────────────────────────────'
$FallbackVerifyPs1 = Join-Path $ScriptDir 'fallback-chain-verify.ps1'
if (Test-Path $FallbackVerifyPs1) {
    $fallbackCode = 1
    try {
        & $FallbackVerifyPs1 -StatusOnly
        $fallbackCode = $LASTEXITCODE
    } catch {
        Write-Host "⚠️  Fallback chain verification failed to run: $($_.Exception.Message)"
    }
    if ($fallbackCode -eq 0) {
        Write-Host '✅ LM Studio (hard-required tier) is up; other tiers are listed above'
    } else {
        Write-Host '⚠️  LM Studio (hard-required tier) is DOWN; failover is not fully armed (services stay up)'
    }
} else {
    Write-Host "⚠️  Fallback chain verification script not found at $FallbackVerifyPs1"
}
Write-Host ''

# ── glm-5.3-flash Ultimate Fallback Status ───────────────────────────────────────────
# When all other pathways (LM Studio, Ollama, cloud APIs) are blocked, agents can
# queue tasks for glm-5.3-flash execution. This is the last-resort pathway that always works.
Write-Host ''
if ($Glm52Available -and $env:GLM52_API_KEY) {
    Write-Host '✅ glm-5.3-flash Ultimate Fallback ACTIVE (all pathways blocked → glm-5.3-flash)'
    Write-Host "   Queue any task when LM Studio/Ollama unavailable"
    Write-Host "   Endpoint: $($env:GLM52_ENDPOINT)"
} else {
    Write-Host '⚠️  glm-5.3-flash Ultimate Fallback NOT AVAILABLE'
    Write-Host '   Setup: bash bin/orama-system/skills/glm52-fallback/setup-glm52.sh'
}
Write-Host ''

if ($LanPeer) {
    $retrySeconds = if ($env:LAN_PEER_DEGRADED_RETRY_SECONDS) { $env:LAN_PEER_DEGRADED_RETRY_SECONDS } else { '900' }
    if (-not (Invoke-LanPeerSession -LanArgs @('should-retry'))) {
        _Warn 'lan-peer' "macOS-only degraded mode active; next peer retry waits for LAN_PEER_DEGRADED_RETRY_SECONDS=$retrySeconds"
    } elseif (Invoke-LanPeerProbe) {
        $null = Invoke-LanPeerSession -LanArgs @('record-success')
        Invoke-LanPeerOutboxFlush
    } else {
        $null = Invoke-LanPeerSession -LanArgs @('record-failure', '--error', 'probe_lan_peer.py failed')
        _Warn 'lan-peer' 'skipping outbox flush until peer portal probe passes'
    }

    # Inbound half: did a Mac drop arrive? (local files only, independent of the probe result)
    Invoke-LanPeerInboxCheck

    # ── LM Link watcher autostart (detached process, per-repo PID file, idempotent) ──
    try {
        $LmLinkWatchScript = Join-Path $RepoRoot 'scripts\lm_link_watch.ps1'
        if (-not (Test-Path $LmLinkWatchScript)) {
            _Warn 'lan-peer' "lm_link_watch.ps1 not found at: $LmLinkWatchScript - skipping watcher autostart"
        } else {
            $watchPidFile = Join-Path $LogDir 'lm_link_watch.pid'
            $watchPid = Life-ReadPid $watchPidFile
            if ($watchPid -gt 0 -and (Life-PidMatches $watchPid '^(powershell|pwsh)$' 'lm_link_watch')) {
                _Info 'lan-peer' "lm-link-watch already running (PID $watchPid)"
            } else {
                $null = New-Item -ItemType Directory -Force -Path $LogDir
                $watchLog = Join-Path $LogDir 'lm_link_watch.log'
                $newWatchPid = Life-Spawn -LogFile $watchLog -PidFile $watchPidFile -WorkDir $RepoRoot `
                    -Cmd @('powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $LmLinkWatchScript)
                if ($newWatchPid -gt 0) {
                    _Info 'lan-peer' "lm-link-watch started detached (PID $newWatchPid, log $watchLog)"
                } else {
                    _Warn 'lan-peer' 'lm-link-watch failed to start'
                }
            }
        }
    } catch {
        _Warn 'lan-peer' "failed to start lm-link-watch: $($_.Exception.Message)"
    }

    # ── LAN peer pulse autostart: read-only both-direction health, every LAN_PEER_PULSE_SECONDS (default 1800) ──
    try {
        $PulseScript = Join-Path $RepoRoot 'bin\orama-system\skills\hermes-harness\scripts\lan_peer_pulse.py'
        if (-not (Test-Path $PulseScript)) {
            _Warn 'lan-peer' "lan_peer_pulse.py not found at: $PulseScript - skipping pulse autostart"
        } else {
            $pulsePidFile = Join-Path $LogDir 'lan_peer_pulse.pid'
            $pulsePid = Life-ReadPid $pulsePidFile
            if ($pulsePid -gt 0 -and (Life-PidMatches $pulsePid '^pythonw?[0-9.]*$' 'lan_peer_pulse')) {
                _Info 'lan-peer' "lan-peer-pulse already running (PID $pulsePid)"
            } else {
                $null = New-Item -ItemType Directory -Force -Path $LogDir
                $pulseLog = Join-Path $LogDir 'lan_peer_pulse.log'
                $newPulsePid = Life-Spawn -LogFile $pulseLog -PidFile $pulsePidFile -WorkDir $RepoRoot `
                    -Cmd @($UsPython, '-X', 'utf8', $PulseScript)
                if ($newPulsePid -gt 0) {
                    _Info 'lan-peer' "lan-peer-pulse started detached (PID $newPulsePid, log $pulseLog)"
                } else {
                    _Warn 'lan-peer' 'lan-peer-pulse failed to start'
                }
            }
        }
    } catch {
        _Warn 'lan-peer' "failed to start lan-peer-pulse: $($_.Exception.Message)"
    }

    # ── AutoResearcher fallback watcher autostart: 15-minute report-only check, detached, idempotent ──
    # Identity comes from AUTORESEARCHER_AGENT_ID (default win-researcher); PT_STATE_DIR is explicit because the
    # run worktrees are linked git worktrees (the PT state-authority guard refuses an implicit state directory).
    # Set AUTORESEARCHER_WATCH_DISABLE=1 to skip it.
    try {
        $WatchScript = Join-Path $RepoRoot 'scripts\cline_autoresearcher_watch.ps1'
        if ($env:AUTORESEARCHER_WATCH_DISABLE -eq '1') {
            _Info 'lan-peer' 'autoresearcher-watch autostart disabled (AUTORESEARCHER_WATCH_DISABLE=1)'
        } elseif (-not (Test-Path $WatchScript)) {
            _Warn 'lan-peer' "cline_autoresearcher_watch.ps1 not found at: $WatchScript - skipping watcher autostart"
        } else {
            $arPidFile = Join-Path $LogDir 'autoresearcher_watch.pid'
            $arPid = Life-ReadPid $arPidFile
            if ($arPid -gt 0 -and (Life-PidMatches $arPid '^(powershell|pwsh)$' 'cline_autoresearcher_watch')) {
                _Info 'lan-peer' "autoresearcher-watch already running (PID $arPid)"
            } else {
                $arAgent = if ($env:AUTORESEARCHER_AGENT_ID) { $env:AUTORESEARCHER_AGENT_ID } else { 'win-researcher' }
                $arState = if ($env:PT_STATE_DIR) { $env:PT_STATE_DIR } else { Join-Path $env:USERPROFILE (Join-Path '.orama-state' $arAgent) }
                $null = New-Item -ItemType Directory -Force -Path $LogDir, $arState
                $arLog = Join-Path $LogDir 'autoresearcher-watch.log'
                $newArPid = Life-Spawn -LogFile $arLog -PidFile $arPidFile -WorkDir $RepoRoot `
                    -EnvExtra @{ PT_AGENT_ID = $arAgent; PT_STATE_DIR = $arState; PYTHONUTF8 = '1' } `
                    -Cmd @('powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $WatchScript,
                           '-RepoRoot', $RepoRoot, '-UsPython', $UsPython, '-LogDir', $LogDir)
                if ($newArPid -gt 0) {
                    _Info 'lan-peer' "autoresearcher-watch started detached (PID $newArPid, agent $arAgent, log $arLog)"
                } else {
                    _Warn 'lan-peer' 'autoresearcher-watch failed to start'
                }
            }
        }
    } catch {
        _Warn 'lan-peer' "failed to start autoresearcher-watch: $($_.Exception.Message)"
    }
}

if (-not $NoOpen) {
    Open-Browser $PortalUrl
}

# Explicit success: a relaunching parent relays this exit code (see Invoke-LauncherRelaunch).
exit 0
