[CmdletBinding()]
param([ValidateSet('Inspect','Enable','Disable')][string]$Mode='Inspect')
$ErrorActionPreference = 'Stop'
$rule = 'PlanStudio.TeamHttps.Local.8766.v1'
$label = 'Plan Studio - team HTTPS (physical LAN only)'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($Mode -ne 'Inspect' -and !$isAdmin) {
    $pwsh = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arg = '-NoProfile -ExecutionPolicy RemoteSigned -File "{0}" -Mode {1}' -f $PSCommandPath,$Mode
    $run = Start-Process -FilePath $pwsh -ArgumentList $arg -Verb RunAs -WindowStyle Hidden -Wait -PassThru
    if ($run.ExitCode -ne 0) { throw "Windows did not apply the firewall change ($($run.ExitCode))." }
    Write-Output "Firewall change completed: $Mode"
    exit 0
}
$existing = Get-NetFirewallRule -Name $rule -PolicyStore PersistentStore -ErrorAction SilentlyContinue
if ($Mode -eq 'Disable') {
    if ($existing) { Remove-NetFirewallRule -Name $rule -PolicyStore PersistentStore }
    Write-Output 'The Plan Studio team HTTPS firewall exception is disabled.'
    exit 0
}
$list = @(Get-NetTCPConnection -State Listen -LocalPort 8766 -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -match '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' })
if ($list.Count -ne 1) { throw 'Start the local Plan Studio team workspace first (one physical LAN listener on port 8766 is required).' }
$listener = $list[0]
$ip = $listener.LocalAddress
$addr = Get-NetIPAddress -AddressFamily IPv4 -IPAddress $ip
$adapter = @(Get-NetAdapter -Physical | Where-Object { $_.ifIndex -eq $addr.InterfaceIndex -and $_.Status -eq 'Up' })
if ($adapter.Count -ne 1) { throw 'The listener is not on one active physical LAN adapter.' }
$processInfo = Get-CimInstance Win32_Process -Filter ('ProcessId='+$listener.OwningProcess)
if (!$processInfo.ExecutablePath -or $processInfo.Name -notmatch '^python(w)?\.exe$' -or $processInfo.CommandLine -notmatch '(?i)workbench\.py') {
    throw 'The listener is not the Plan Studio Python workspace.'
}
$ipBytes = [Net.IPAddress]::Parse($ip).GetAddressBytes()
$bits = [int]$addr.PrefixLength
for ($i=0; $i -lt 4; $i++) {
    $take = [Math]::Max(0,[Math]::Min(8,$bits-8*$i))
    $mask = (255 -shl (8-$take)) -band 255
    $ipBytes[$i] = $ipBytes[$i] -band $mask
}
$cidr = ($ipBytes -join '.') + '/' + $bits
$profile = [string](Get-NetConnectionProfile -InterfaceIndex $addr.InterfaceIndex).NetworkCategory
if ($profile -eq 'DomainAuthenticated') { $profile = 'Domain' }
if ($profile -notin 'Public','Private','Domain') { throw 'Network category unavailable.' }
$argsRule = @{
    Name=$rule; DisplayName=$label; Direction='Inbound'; Action='Allow'; Profile=$profile;
    Enabled='True'; LocalPort=8766; LocalAddress=$ip; RemoteAddress=$cidr; Protocol='TCP';
    Program=$processInfo.ExecutablePath; InterfaceAlias=$adapter[0].Name; EdgeTraversalPolicy='Block';
    PolicyStore='PersistentStore'
}
if ($Mode -eq 'Enable') {
    if ($existing) { Remove-NetFirewallRule -Name $rule -PolicyStore PersistentStore }
    New-NetFirewallRule @argsRule | Out-Null
    $existing = Get-NetFirewallRule -Name $rule -PolicyStore PersistentStore
}
[pscustomobject]@{
    Address="https://${ip}:8766/"; Interface=$adapter[0].Name; LocalAddress=$ip; SourceSubnet=$cidr;
    Profile=$profile; Program=$processInfo.ExecutablePath; RuleInPersistentStore=[bool]$existing
} | Format-List
