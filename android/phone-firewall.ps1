param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$builtIn = Join-Path $PSHOME 'Modules'
$env:PSModulePath = (@($builtIn) + @($env:PSModulePath -split ';' | Where-Object { $_ -and $_ -ne $builtIn })) -join ';'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (!$admin) {
    $arguments = '-NoProfile -File "' + $PSCommandPath + '"'
    if ($Remove) { $arguments += ' -Remove' }
    $p = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -Verb RunAs -WindowStyle Hidden -PassThru -Wait
    exit $p.ExitCode
}
$name = 'PrintPulse-Home-Hub-8787'
if ($Remove) {
    Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    return
}
$dir = Join-Path $env:LOCALAPPDATA 'PrintPulseAI'
$ip = (Get-Content -Raw -LiteralPath (Join-Path $dir 'mobile-host.json') | ConvertFrom-Json).host
$addr = [Net.IPAddress]::Parse($ip)
$b = $addr.GetAddressBytes()
if ($b.Length -ne 4 -or !($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) {
    throw 'Expected the configured private IPv4 address of the PC.'
}
$iface = Get-NetIPAddress -AddressFamily IPv4 -IPAddress $addr.IPAddressToString | Select-Object -First 1
if (!$iface) { throw 'The configured hub address is not assigned to this PC.' }
$prefix = [int]$iface.PrefixLength
for($i=0;$i -lt 4;$i++) {
    $bits = [Math]::Max(0,[Math]::Min(8,$prefix-8*$i))
    $mask = if($bits) { (255 -shl (8-$bits)) -band 255 } else { 0 }
    $b[$i] = $b[$i] -band $mask
}
$network = ($b -join '.') + '/' + $prefix
$existing = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
if ($existing) {
    Set-NetFirewallRule -Name $name -Enabled True -Direction Inbound -Action Allow -LocalAddress $ip -RemoteAddress $network -Protocol TCP -LocalPort 8787 -InterfaceAlias $iface.InterfaceAlias -Profile Any | Out-Null
} else {
    New-NetFirewallRule -Name $name -DisplayName 'PrintPulse private home hub (HTTPS)' -Direction Inbound -Action Allow -LocalAddress $ip -RemoteAddress $network -Protocol TCP -LocalPort 8787 -InterfaceAlias $iface.InterfaceAlias -Profile Any | Out-Null
}
