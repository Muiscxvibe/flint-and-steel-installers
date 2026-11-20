[CmdletBinding(PositionalBinding = $false)]
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$FtpPort = 2121
$Server = '90.255.226.121'
$ServerPort = 25565
$CaHash = 'be6c6f0c1456666ef85754fc026b0d755e5f69a610c1a13008a1b45e7b88fbc3'
$GoldHen = '/data/GoldHEN'
$PluginDir = "$GoldHen/plugins"
$Ini = "$GoldHen/plugins.ini"
$Servers = '/data/lce-servers.conf'
$Account = '/data/lce-account.conf'
$Ca = '/data/lce-account-ca.pem'
$Utf8 = [System.Text.UTF8Encoding]::new($false, $true)

function Find-Console {
    $route = [System.Net.Sockets.UdpClient]::new()
    try {
        $route.Connect($Server, $ServerPort)
        $address = $route.Client.LocalEndPoint.Address.ToString()
    } finally { $route.Dispose() }
    if ($address -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)') {
        throw 'No private IPv4 route found. Connect to the same home network as your PS4.'
    }
    Write-Host 'Looking for GoldHEN FTP on your local network...'
    $prefix = $address.Substring(0, $address.LastIndexOf('.'))
    $pending = foreach ($number in 1..254) {
        $candidate = "$prefix.$number"
        if ($candidate -eq $address) { continue }
        $client = [System.Net.Sockets.TcpClient]::new()
        [pscustomobject]@{ Address = $candidate; Client = $client; Task = $client.ConnectAsync($candidate, $FtpPort) }
    }
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(2)
        while ([DateTime]::UtcNow -lt $deadline -and @($pending | Where-Object { -not $_.Task.IsCompleted }).Count) {
            Start-Sleep -Milliseconds 50
        }
        $found = @(foreach ($probe in $pending) {
            if (-not $probe.Task.IsCompleted -or $probe.Task.IsFaulted -or -not $probe.Client.Connected) { continue }
            $stream = $probe.Client.GetStream()
            $stream.ReadTimeout = 700
            $reader = [System.IO.StreamReader]::new($stream)
            try {
                if ($reader.ReadLine() -match '^220 .*?(GoldHEN|PS4)') { $probe.Address }
            } catch [System.IO.IOException] {
                continue
            } finally { $reader.Dispose() }
        })
    } finally {
        foreach ($probe in $pending) { $probe.Client.Dispose() }
    }
    if ($found.Count -gt 1) { throw 'Keep only your PS4 FTP server enabled, then retry.' }
    if ($found.Count -eq 0) { throw 'PS4 not found. Enable GoldHEN FTP and put both devices on the same network. Try again with your VPN off.' }
    return $found[0]
}

function New-FtpRequest($path, $method) {
    $request = [System.Net.FtpWebRequest]::Create("ftp://${script:ConsoleAddress}:$FtpPort$path")
    $request.Method = $method
    $request.Credentials = [System.Net.NetworkCredential]::new('anonymous', '')
    $request.Proxy = $null
    $request.UsePassive = $true
    $request.UseBinary = $true
    $request.KeepAlive = $false
    $request.Timeout = 35000
    $request.ReadWriteTimeout = 35000
    return $request
}

function Get-ListingSize($path) {
    $slash = $path.LastIndexOf('/')
    $directory = $path.Substring(0, $slash + 1)
    $name = $path.Substring($slash + 1)
    $response = (New-FtpRequest $directory 'LIST').GetResponse()
    try {
        $reader = [System.IO.StreamReader]::new($response.GetResponseStream())
        try {
            foreach ($line in ($reader.ReadToEnd() -split '\r?\n')) {
                $fields = $line.Trim() -split '\s+', 9
                if ($fields.Count -eq 9 -and ($fields[8] -split '/')[-1] -ceq $name) {
                    return [int64]$fields[4]
                }
            }
        } finally { $reader.Dispose() }
    } finally { $response.Dispose() }
    return $null
}

function Get-Remote($path) {
    try {
        $response = (New-FtpRequest $path 'RETR').GetResponse()
    } catch [System.Net.WebException] {
        $failed = $_.Exception.Response
        if ($null -eq $failed) { throw }
        $status = [int]$failed.StatusCode
        $failed.Dispose()
        if ($status -eq 550 -and $null -eq (Get-ListingSize $path)) { return $null }
        throw
    }
    try {
        $stream = $response.GetResponseStream()
        $memory = [System.IO.MemoryStream]::new()
        try { $stream.CopyTo($memory); return ,$memory.ToArray() }
        finally { $memory.Dispose(); $stream.Dispose() }
    } finally { $response.Dispose() }
}

function Test-SameBytes([byte[]]$left, [byte[]]$right) {
    if ($null -eq $left -or $null -eq $right) { return ($null -eq $left -and $null -eq $right) }
    return ([Convert]::ToBase64String($left) -ceq [Convert]::ToBase64String($right))
}

function Set-Remote($path, [byte[]]$bytes, $suffix, [switch]$Plugin) {
    $pending = "${path}.flint-$suffix.tmp"
    try {
        $request = New-FtpRequest $pending 'STOR'
        $request.ContentLength = $bytes.Length
        $stream = $request.GetRequestStream()
        try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
        $request.GetResponse().Dispose()
        $valid = if ($Plugin) { (Get-ListingSize $pending) -eq $bytes.Length }
                 else { Test-SameBytes (Get-Remote $pending) $bytes }
        if (-not $valid) { throw "Upload verification failed for $path." }
        $rename = New-FtpRequest $pending 'RENAME'
        $rename.RenameTo = $path.Substring($path.LastIndexOf('/') + 1)
        $rename.GetResponse().Dispose()
        $valid = if ($Plugin) { (Get-ListingSize $path) -eq $bytes.Length }
                 else { Test-SameBytes (Get-Remote $path) $bytes }
        if (-not $valid) { throw "Saved file verification failed for $path." }
    } finally {
        try { (New-FtpRequest $pending 'DELE').GetResponse().Dispose() }
        catch [System.Net.WebException] { if ($_.Exception.Response) { $_.Exception.Response.Dispose() } }
    }
}

function Ensure-Directory($path) {
    try { (New-FtpRequest $path 'MKD').GetResponse().Dispose() }
    catch [System.Net.WebException] { if ($_.Exception.Response) { $_.Exception.Response.Dispose() } }
    (New-FtpRequest "$path/" 'LIST').GetResponse().Dispose()
}

function Convert-Ini([string]$text, $target) {
    $lines = [System.Collections.Generic.List[string]]::new()
    $inTitle = $false
    $seenTitle = $false
    if ($text.Length) {
        foreach ($line in ($text -replace '\r?\n\z','' -split '\r?\n')) {
            $item = $line.Trim()
            if ($item -match '^\[.*\]$') {
                $inTitle = $item -eq '[CUSA00265]'
                $lines.Add($line)
                if ($inTitle -and -not $seenTitle) {
                    $lines.Add("$target=true")
                    $seenTitle = $true
                }
                continue
            }
            if ($inTitle -and $item -match '^(\/.*\/(?:lce_superplugin|mc195_lce_session)(?:[_-][a-z0-9-]+)?\.prx)\s*=') {
                if ($Matches[1] -cne $target) { $lines.Add("$($Matches[1])=false") }
                continue
            }
            $lines.Add($line)
        }
    }
    if (-not $seenTitle) {
        if ($lines.Count) { $lines.Add('') }
        $lines.Add('[CUSA00265]')
        $lines.Add("$target=true")
    }
    return ($lines -join "`n") + "`n"
}

function Read-Verified($path, $expected) {
    $bytes = [System.IO.File]::ReadAllBytes((Join-Path $PSScriptRoot $path))
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try { $actual = [BitConverter]::ToString($sha256.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
    finally { $sha256.Dispose() }
    if ($actual -cne $expected) { throw "Checksum failed for $path. Extract a fresh copy of the release ZIP." }
    return ,$bytes
}

function Install-Plugin($hash, [byte[]]$pluginBytes, [byte[]]$caBytes) {
    $suffix = [Guid]::NewGuid().ToString('N').Substring(0, 12)
    $target = "$PluginDir/mc195_lce_session_$($hash.Substring(0, 16)).prx"
    Ensure-Directory $GoldHen
    Ensure-Directory $PluginDir

    $paths = @($Ca, $Servers, $Account, $Ini)
    $old = @{}
    foreach ($path in $paths) { $old[$path] = Get-Remote $path }
    $iniText = if ($null -ne $old[$Ini]) { $Utf8.GetString($old[$Ini]).TrimStart([char]0xfeff) } else { '' }
    $accountLines = if ($null -ne $old[$Account]) { $Utf8.GetString($old[$Account]) -split '\r?\n' }
    $identity = if ($accountLines.Count -gt 3) { $accountLines[3].Trim() } else { '' }
    if ($identity -cnotmatch '^[0-9a-f]{64}$') {
        $random = [byte[]]::new(32)
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($random) } finally { $rng.Dispose() }
        $identity = [BitConverter]::ToString($random).Replace('-', '').ToLowerInvariant()
    }
    $updated = @{
        $Ca = $caBytes
        $Servers = $Utf8.GetBytes("LCE Server|$Server|$ServerPort`n")
        $Account = $Utf8.GetBytes("$Server`n$ServerPort`nhttps://${Server}:$ServerPort/v1/auth`n$identity`n")
        $Ini = $Utf8.GetBytes((Convert-Ini $iniText $target))
    }
    $changed = @($paths | Where-Object { -not (Test-SameBytes $old[$_] $updated[$_]) })
    Write-Host 'Uploading the verified plugin...'
    Set-Remote $target $pluginBytes $suffix -Plugin
    foreach ($path in $changed) {
        if ($null -ne $old[$path]) { Set-Remote "${path}.bak-$suffix" $old[$path] $suffix }
    }

    $attempted = [System.Collections.Generic.List[string]]::new()
    try {
        foreach ($path in $changed) {
            $attempted.Add($path)
            Set-Remote $path $updated[$path] $suffix
        }
    } catch {
        $failure = $_
        $attempted.Reverse()
        foreach ($path in $attempted) {
            try {
                if ($null -ne $old[$path]) { Set-Remote $path $old[$path] $suffix }
                elseif ($null -ne (Get-Remote $path)) { (New-FtpRequest $path 'DELE').GetResponse().Dispose() }
            } catch { Write-Warning "Restore failed for $path. Backup suffix: .bak-$suffix" }
        }
        throw $failure
    }
    if ($changed.Count) { Write-Host "Configuration backup suffix: .bak-$suffix" }
}

try {
    if ($args.Count) { throw 'This installer has no address options.' }
    $manifest = Get-Content (Join-Path $PSScriptRoot 'builds.json') -Raw | ConvertFrom-Json
    $plugin = Read-Verified $manifest.file $manifest.sha256
    $certificate = Read-Verified 'lce-account-ca.pem' $CaHash
    Write-Host "Verified $($manifest.build)."
    if ($DryRun) { exit 0 }
    if ((Read-Host 'Close Minecraft on the PS4. Is it closed? [y/N]').Trim() -notin @('y', 'yes')) {
        throw 'Close Minecraft and run the installer again.'
    }
    $script:ConsoleAddress = Find-Console
    Install-Plugin $manifest.sha256 $plugin $certificate
    Write-Host 'Done. Start Minecraft and choose Update Later if prompted.'
    Write-Host 'Find LCE Server under Play Game > Join.'
} catch {
    Write-Host "Install stopped. $($_.Exception.Message)"
    exit 1
}
