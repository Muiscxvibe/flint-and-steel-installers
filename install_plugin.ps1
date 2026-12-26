[CmdletBinding(PositionalBinding = $false)]
param([switch]$DryRun, [string]$File)

$ErrorActionPreference = 'Stop'
$Version = '1.4.0'
$FtpSrvUrl = 'https://github.com/ps5-payload-dev/ftpsrv/releases/download/v0.23/ftpsrv-ps5.elf'
$FtpSrvHash = '93a20d6279e41af4a3d7c5d19edfa7954711a30e6dee921f7a33f3e447ef2ab9'
$FtpPort = 2121
$ElfPort = 9021
$LoaderHash = 'ae1f0a6c10e18abe655034c0dd3c5467ae9b522a0c28ff5ca4d3555acc3fdd7a'
$LoaderLog = '/data/ps5-plugin-port/loader.log'
$Pldmgr = '/data/pldmgr'
$LoaderDir = "$Pldmgr/payloads/local/ps4plugins"
$Autoload = "$Pldmgr/autoload.txt"
$AutoloadEntry = 'local/ps4plugins'
$Latin1 = [System.Text.Encoding]::GetEncoding(28591)
$script:Ps5 = $null
$Server = '185.36.205.4'
$ServerPort = 7865
$CaHash = '1cad03f676b9f0fbc31aba791a691d1f1502ffb9308298f7f141aca36ff68970'
$GoldHen = '/data/GoldHEN'
$PluginDir = "$GoldHen/plugins"
$Ini = "$GoldHen/plugins.ini"
$Servers = '/data/lce-servers.conf'
$Account = '/data/lce-account.conf'
$Ca = '/data/lce-account-ca.pem'
$Utf8 = [System.Text.UTF8Encoding]::new($false, $true)
$PluginRepo = 'Muiscxvibe/lce-ps4-superplugin'
$ManifestUrl = "https://raw.githubusercontent.com/$PluginRepo/main/official-builds.json"
$Releases = "https://github.com/$PluginRepo/releases/download"
$UserAgent = 'flint-and-steel-installer'
$MaxPrx = 64MB
$Offline = 'Could not reach GitHub to get the current official plugin. Connect this computer to the internet and retry. Nothing was installed.'
[System.Net.ServicePointManager]::SecurityProtocol = [System.Net.ServicePointManager]::SecurityProtocol -bor [System.Net.SecurityProtocolType]::Tls12

# Connects to one port on every other address of the local /24 and returns what answered.
function Connect-Network($prefix, $own, $port, $seconds) {
    $pending = foreach ($number in 1..254) {
        $candidate = "$prefix.$number"
        if ($candidate -eq $own) { continue }
        $client = [System.Net.Sockets.TcpClient]::new()
        [pscustomobject]@{ Address = $candidate; Client = $client; Task = $client.ConnectAsync($candidate, $port) }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    while ([DateTime]::UtcNow -lt $deadline -and @($pending | Where-Object { -not $_.Task.IsCompleted }).Count) {
        Start-Sleep -Milliseconds 50
    }
    foreach ($probe in $pending) {
        if ($probe.Task.IsCompleted -and -not $probe.Task.IsFaulted -and $probe.Client.Connected) { $probe }
        else { $probe.Client.Dispose() }
    }
}

function Test-Port($address, $port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try { return ($client.ConnectAsync($address, $port).Wait(3000) -and $client.Connected) }
    catch { return $false }
    finally { $client.Dispose() }
}

# PS4, PS5, 'ftpsrv' for one without an ELF loader, 'other' for an unknown FTP server. Fails if there is no greeting in time.
function Read-Kind($client, $address, $milliseconds) {
    $stream = $client.GetStream()
    $stream.ReadTimeout = $milliseconds
    $reader = [System.IO.StreamReader]::new($stream)
    try {
        $banner = ''
        do {
            $line = $reader.ReadLine()
            $banner += "$line`n"
        } while ($line -match '^220-')
    } finally { $reader.Dispose() }
    if ($null -eq $line) { throw 'No greeting.' }
    if ($banner -match '(?s)^220[- ].*?(GoldHEN|PS4)') { return 'PS4' }
    if ($banner -match '(?s)^220[- ].*?ftpsrv') { if (Test-Port $address $ElfPort) { return 'PS5' } else { return 'ftpsrv' } }
    return 'other'
}

function Get-NoLoaderText($address) {
    return "Found ftpsrv at $address but no ELF loader on port $ElfPort. On the PS5, run your jailbreak so the ELF loader is on, then retry. Nothing was installed."
}

# A slow network (a phone hotspot) can miss the search. Asks this one address again, patiently.
function Wait-Ftp($address, [switch]$Detected, [switch]$Started, [switch]$Final) {
    $refused = $true
    Write-Host "Waiting for the FTP server at $address..."
    foreach ($pause in 0, 2, 4) {
        Start-Sleep -Seconds $pause
        $client = [System.Net.Sockets.TcpClient]::new()
        try {
            if (-not $client.ConnectAsync($address, $FtpPort).Wait(10000)) { $refused = $false; $reason = "Timeout"; continue }
            $refused = $false
            $kind = Read-Kind $client $address 10000
        } catch {
            $failure = $_.Exception.GetBaseException()
            $reason = $failure.Message
            if ($failure.SocketErrorCode -ne 'ConnectionRefused') { $refused = $false }
            continue
        } finally { $client.Dispose() }
        if ($Started -and $kind -ne 'PS5') { throw 'Could not verify PS5 ftpsrv after startup. Check the console.' }
        if ($kind -eq 'other') {
            throw "The FTP server at $address is not GoldHEN or ftpsrv. On the PS5, stop the other FTP server, start ftpsrv and retry. Nothing was installed."
        }
        if ($kind -eq 'ftpsrv') { throw (Get-NoLoaderText $address) }
        return [pscustomobject]@{ Kind = $kind; Address = $address }
    }
    Write-Host "$address does not answer on FTP port $FtpPort ($reason)."
    if (-not $Started -and $refused -and (Test-Port $address $ElfPort)) {
        Write-Host 'Check Settings > Network > Connection Status > View Connection Status on your PS5.'
        if ("$(Read-Host "Is $address your PS5? Start ftpsrv for this session? [y/N]")".Trim() -in @('y','yes')) {
            $bytes = Get-Web $FtpSrvUrl 1MB
            if (-not $bytes -or (Get-Sha256 $bytes) -ne $FtpSrvHash) { throw 'PS5 ftpsrv download or checksum failed. Nothing sent.' }
            if (-not (Test-Port $address $FtpPort)) {
                Write-Host 'Starting PS5 ftpsrv...'
                $client = [System.Net.Sockets.TcpClient]::new()
                try {
                    if (-not $client.ConnectAsync($address, $ElfPort).Wait(10000)) { throw 'PS5 loader timed out.' }
                    $client.SendTimeout = 10000
                    $client.GetStream().Write($bytes, 0, $bytes.Length)
                } finally { $client.Dispose() }
            }
            return Wait-Ftp $address -Started
        }
    }
    if (($Detected -or $Started) -and -not $Final) {
        Write-Host 'PS4: enable GoldHEN FTP. PS5: check ftpsrv. On a hotspot, try home Wi-Fi.'
        $target = Read-Address $address
        $alreadySent = $Started -and $target -eq $address
        return Wait-Ftp $target -Started:$alreadySent -Final
    }
    throw 'Check ftpsrv on PS5 or GoldHEN FTP on PS4. Check that both devices can communicate on the same network.'
}

function Read-Address($previous) {
    $hint = if ($previous) { "Type R to retry $previous, " } else { 'No console found. ' }
    $text = "$(Read-Host ($hint + 'type the console IP, or press Enter to stop'))".Trim()
    if ($previous -and $text -eq 'r') { return $previous }
    if (-not $text) {
        throw 'No console found. PS4: turn on GoldHEN FTP. PS5: run your jailbreak with its ELF loader and start ftpsrv. Keep the console on the same network and try with your VPN off.'
    }
    $parsed = $null
    if ($text -notmatch '^(10\.\d+|172\.(1[6-9]|2[0-9]|3[01])|192\.168)\.\d+\.\d+$' -or -not [System.Net.IPAddress]::TryParse($text, [ref]$parsed) -or $text -ne $parsed.ToString()) {
        throw "$text is not an address on a home network. Nothing was installed."
    }
    return $text
}

function Find-Console {
    $route = [System.Net.Sockets.UdpClient]::new()
    try {
        $route.Connect($Server, $ServerPort)
        $address = $route.Client.LocalEndPoint.Address.ToString()
    } finally { $route.Dispose() }
    if ($address -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)') {
        throw 'No private IPv4 route found. Connect to the same home network as your console.'
    }
    Write-Host 'Looking for your PS4 or PS5 on your local network...'
    $prefix = $address.Substring(0, $address.LastIndexOf('.'))
    foreach ($seconds in 3, 7) {
        $found = @(foreach ($probe in @(Connect-Network $prefix $address $FtpPort $seconds)) {
            try {
                $kind = Read-Kind $probe.Client $probe.Address 5000
                if ($kind -ne 'other') { [pscustomobject]@{ Kind = $kind; Address = $probe.Address } }
            } catch {
                continue
            } finally { $probe.Client.Dispose() }
        })
        $consoles = @($found | Where-Object { $_.Kind -ne 'ftpsrv' })
        if ($consoles.Count) { break }
        $loaders = @(Connect-Network $prefix $address $ElfPort $seconds)
        foreach ($probe in $loaders) { $probe.Client.Dispose() }
        if ($loaders.Count -or $found.Count) { break }
    }
    if ($consoles.Count -eq 1) { return $consoles[0] }
    if ($consoles.Count -gt 1) {
        Write-Host 'Found more than one console:'
        for ($number = 1; $number -le $consoles.Count; $number++) {
            Write-Host "  $number. $($consoles[$number - 1].Kind) at $($consoles[$number - 1].Address)"
        }
        $answer = (Read-Host "Install on which one? [1-$($consoles.Count)]").Trim()
        if ($answer -notin @(1..$consoles.Count | ForEach-Object { "$_" })) { throw 'No console chosen. Nothing was installed.' }
        return $consoles[[int]$answer - 1]
    }
    if ($loaders.Count) {
        if ($loaders.Count -gt 1) {
            Write-Host "Possible consoles: $($loaders.Address -join ', ')"
            return Wait-Ftp (Read-Address)
        }
        return Wait-Ftp $loaders[0].Address -Detected
    }
    if ($found.Count) { throw (Get-NoLoaderText $found[0].Address) }
    return Wait-Ftp (Read-Address)
}

# Success is any 2xx reply: ftpsrv up to v0.23 answers 226 where newer versions answer 200 or 250.
# PS5 ftpsrv needs the SELF command on the same connection as the transfers, which FtpWebRequest cannot send.
function Read-Reply {
    $reply = ''
    do {
        $line = $script:Ps5.Reader.ReadLine()
        if ($null -eq $line) { throw 'The PS5 closed the FTP connection.' }
        $reply += "$line`n"
    } until ($line -match '^\d{3}( |$)')
    return $reply.TrimEnd()
}

function Send-Ftp($command) {
    $bytes = $Latin1.GetBytes("$command`r`n")
    $script:Ps5.Stream.Write($bytes, 0, $bytes.Length)
    return Read-Reply
}

function Assert-Ftp($command, $firstDigit = '2') {
    $reply = Send-Ftp $command
    if (-not $reply.StartsWith($firstDigit)) { throw "PS5 FTP refused $command ($reply)." }
}

function Open-Ps5Ftp {
    foreach ($pause in 0, 2, 4) {
        Start-Sleep -Seconds $pause
        try { Connect-Ps5Ftp; return }
        catch {
            $cause = $_.Exception.GetBaseException()
            if ($pause -eq 4 -or ($cause -isnot [System.Net.Sockets.SocketException] -and $cause -isnot [System.IO.IOException])) { throw }
            Write-Host "Reconnecting to PS5 at $script:ConsoleAddress..."
        }
    }
}

function Connect-Ps5Ftp {
    if ($script:Ps5) { $script:Ps5.Client.Dispose() }
    $client = [System.Net.Sockets.TcpClient]::new($script:ConsoleAddress, $FtpPort)
    $stream = $client.GetStream()
    $stream.ReadTimeout = 35000
    $stream.WriteTimeout = 35000
    $script:Ps5 = @{ Client = $client; Stream = $stream; Reader = [System.IO.StreamReader]::new($stream, $Latin1) }
    if ((Read-Reply) -notmatch '(?s)^220[- ].*?ftpsrv') { throw 'The FTP server did not identify itself as PS5 ftpsrv.' }
    # ftpsrv logs in on USER alone and has no PASS command.
    $reply = Send-Ftp 'USER anonymous'
    if ($reply -match '^331') { $reply = Send-Ftp 'PASS anonymous' }
    if ($reply -notmatch '^2') { throw "PS5 FTP refused the login ($reply)." }
    Assert-Ftp 'TYPE I'
    # ftpsrv shows signed PS4 files as decrypted ELF files unless SELF mode is off. SELF toggles it.
    $reply = Send-Ftp 'SELF'
    if ($reply -notmatch 'disabled') { $reply = Send-Ftp 'SELF' }
    if ($reply -notmatch '^2.*disabled') {
        throw 'This ftpsrv cannot check uploads (no SELF command). Update ftpsrv on the PS5 and retry. Nothing was installed.'
    }
}

# Runs LIST, RETR or STOR. Returns the reply and, for a download, the bytes.
function Invoke-Transfer($command, [byte[]]$upload) {
    $reply = Send-Ftp 'PASV'
    if (-not ($reply -match '^227.*?\d+,\d+,\d+,\d+,(\d+),(\d+)')) { throw "PS5 FTP refused PASV ($reply)." }
    $data = [System.Net.Sockets.TcpClient]::new($script:ConsoleAddress, ([int]$Matches[1] * 256 + [int]$Matches[2]))
    $memory = [System.IO.MemoryStream]::new()
    try {
        $reply = Send-Ftp $command
        if ($reply -notmatch '^1') { return [pscustomobject]@{ Reply = $reply; Bytes = $null } }
        $stream = $data.GetStream()
        $stream.ReadTimeout = 35000
        $stream.WriteTimeout = 35000
        if ($null -ne $upload) {
            # In parts, so the timeout counts for each part and not for the whole plugin.
            for ($offset = 0; $offset -lt $upload.Length; $offset += 65536) {
                $stream.Write($upload, $offset, [Math]::Min(65536, $upload.Length - $offset))
            }
            $data.Client.Shutdown([System.Net.Sockets.SocketShutdown]::Send)
        } else { $stream.CopyTo($memory) }
        $data.Dispose()
        $reply = Read-Reply
        if ($reply -notmatch '^2') { throw "PS5 FTP transfer failed ($reply)." }
        return [pscustomobject]@{ Reply = $reply; Bytes = $memory.ToArray() }
    } finally { $data.Dispose(); $memory.Dispose() }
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

function Get-Listing($directory) {
    if ($script:Ps5) {
        $result = Invoke-Transfer "LIST $directory"
        if ($null -eq $result.Bytes) { throw "PS5 FTP could not list $directory ($($result.Reply))." }
        return $Latin1.GetString($result.Bytes)
    }
    $response = (New-FtpRequest $directory 'LIST').GetResponse()
    try {
        $reader = [System.IO.StreamReader]::new($response.GetResponseStream())
        try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
    } finally { $response.Dispose() }
}

function Get-ListingSize($path) {
    $slash = $path.LastIndexOf('/')
    $name = $path.Substring($slash + 1)
    foreach ($line in ((Get-Listing $path.Substring(0, $slash + 1)) -split '\r?\n')) {
        $fields = $line.Trim() -split '\s+', 9
        if ($fields.Count -eq 9 -and ($fields[8] -split '/')[-1] -ceq $name) {
            return [int64]$fields[4]
        }
    }
    return $null
}

function Get-Remote($path) {
    if ($script:Ps5) {
        $result = Invoke-Transfer "RETR $path"
        if ($null -ne $result.Bytes) { return ,$result.Bytes }
        if ($result.Reply -match '^550' -and $null -eq (Get-ListingSize $path)) { return $null }
        throw "PS5 FTP could not read $path ($($result.Reply))."
    }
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

function Send-Remote($path, [byte[]]$bytes) {
    if ($script:Ps5) {
        $result = Invoke-Transfer "STOR $path" $bytes
        if ($null -eq $result.Bytes) { throw "PS5 FTP could not write $path ($($result.Reply))." }
        return
    }
    $request = New-FtpRequest $path 'STOR'
    $request.ContentLength = $bytes.Length
    $stream = $request.GetRequestStream()
    try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
    $request.GetResponse().Dispose()
}

function Rename-Remote($from, $to) {
    if ($script:Ps5) {
        Assert-Ftp "RNFR $from" '3'
        Assert-Ftp "RNTO $to"
        return
    }
    $rename = New-FtpRequest $from 'RENAME'
    $rename.RenameTo = $to.Substring($to.LastIndexOf('/') + 1)
    $rename.GetResponse().Dispose()
}

function Remove-Remote($path) {
    if ($script:Ps5) { Assert-Ftp "DELE $path"; return }
    (New-FtpRequest $path 'DELE').GetResponse().Dispose()
}

function Set-Remote($path, [byte[]]$bytes, $suffix, [switch]$Plugin) {
    $pending = "${path}.flint-$suffix.tmp"
    # PS4 FTP can transform PRX data on download, so only its size is checked. PS5 compares every byte.
    $sizeOnly = $Plugin -and -not $script:Ps5
    try {
        Send-Remote $pending $bytes
        $valid = if ($sizeOnly) { (Get-ListingSize $pending) -eq $bytes.Length }
                 else { Test-SameBytes (Get-Remote $pending) $bytes }
        if (-not $valid) { throw "Upload verification failed for $path." }
        Rename-Remote $pending $path
        $valid = if ($sizeOnly) { (Get-ListingSize $path) -eq $bytes.Length }
                 else { Test-SameBytes (Get-Remote $path) $bytes }
        if (-not $valid) { throw "Saved file verification failed for $path." }
    } finally {
        if ($script:Ps5) {
            try { $null = Send-Ftp "DELE $pending" } catch { }
        } else {
            try { Remove-Remote $pending }
            catch [System.Net.WebException] { if ($_.Exception.Response) { $_.Exception.Response.Dispose() } }
        }
    }
}

function Test-Directory($path) { return (Send-Ftp "CWD $path") -match '^2' }

function Ensure-Directory($path) {
    if ($script:Ps5) {
        $null = Send-Ftp "MKD $path"
        if (-not (Test-Directory $path)) { throw "Could not create $path on the PS5." }
        return
    }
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
            if ($inTitle -and $item -match '^(\/.*\/(?:lce_superplugin|mc195_lce_session|mc195_lce_ps5[a-z0-9]*)(?:[_-][a-z0-9-]+)?\.prx)\s*=') {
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

function Get-Sha256([byte[]]$bytes) {
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha256.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
    finally { $sha256.Dispose() }
}

# Returns the body, or $null when GitHub answers 404 (the file is not public yet).
function Get-Web($url, [int64]$limit) {
    $request = [System.Net.HttpWebRequest]::Create($url)
    $request.UserAgent = $UserAgent
    $request.AllowAutoRedirect = $true
    $request.Timeout = 60000
    $request.ReadWriteTimeout = 60000
    try {
        $response = $request.GetResponse()
    } catch [System.Net.WebException] {
        $failed = $_.Exception.Response
        if ($null -eq $failed) { throw $Offline }
        $status = [int]$failed.StatusCode
        $failed.Dispose()
        if ($status -eq 404) { return $null }
        throw "GitHub answered HTTP $status for $url. Try again later."
    }
    try {
        $stream = $response.GetResponseStream()
        $memory = [System.IO.MemoryStream]::new()
        try {
            $buffer = [byte[]]::new(65536)
            while (($read = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                $memory.Write($buffer, 0, $read)
                if ($memory.Length -gt $limit) { throw "Download from $url is larger than expected." }
            }
            return ,$memory.ToArray()
        } catch [System.IO.IOException], [System.Net.WebException] {
            throw $Offline
        } finally { $memory.Dispose(); $stream.Dispose() }
    } finally { $response.Dispose() }
}

function Get-OfficialBuild($kind) {
    $unreadable = 'The official build list on GitHub could not be read. Try again later.'
    $bytes = Get-Web $ManifestUrl 1MB
    if ($null -eq $bytes) { throw 'The official build list is missing from GitHub. Try again later.' }
    try { $manifest = $Utf8.GetString($bytes) | ConvertFrom-Json } catch { throw $unreadable }
    $build = if ($kind -eq 'PS5') { $manifest.current_ps5 } else { $manifest.current }
    if ($kind -eq 'PS5' -and $null -eq $build) { throw 'No official PS5 plugin build is published yet. Nothing was installed. Try again later.' }
    if ($build -isnot [string] -or $build -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$' -or $null -eq $manifest.builds) { throw $unreadable }
    $entry = $manifest.builds.PSObject.Properties | Where-Object { $_.Name -ceq $build } | Select-Object -First 1
    $digest = if ($null -ne $entry) { $entry.Value.prx_sha256 }
    if ($digest -isnot [string] -or $digest -cnotmatch '^[0-9a-f]{64}$') { throw $unreadable }
    return [pscustomobject]@{ Build = $build; Sha256 = $digest }
}

function Get-PluginUrls($build) {
    "$Releases/$build/mc195_lce_session_$build.prx"
    if ($build -match '[0-9]{14}$') { "$Releases/session-plugin-v$($Matches[0])/mc195_lce_session.prx" }
}

function Get-OfficialPlugin($official) {
    foreach ($url in (Get-PluginUrls $official.Build)) {
        $bytes = Get-Web $url $MaxPrx
        if ($null -eq $bytes) { continue }
        if ((Get-Sha256 $bytes) -cne $official.Sha256) {
            throw "The download of $($official.Build) failed its SHA-256 check. Nothing was installed. Try again."
        }
        return ,$bytes
    }
    throw "The current official build $($official.Build) is not available for public download yet. Nothing was installed. Try again later."
}

function Read-LocalPlugin($path, $official) {
    $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $path).ProviderPath)
    if ((Get-Sha256 $bytes) -cne $official.Sha256) {
        throw "$(Split-Path -Leaf $path) is not the current official build $($official.Build) (expected SHA-256 $($official.Sha256)). Nothing was installed."
    }
    return ,$bytes
}

function Read-Verified($path, $expected) {
    $bytes = [System.IO.File]::ReadAllBytes((Join-Path $PSScriptRoot $path))
    $actual = Get-Sha256 $bytes
    if ($actual -cne $expected) { throw "Checksum failed for $path. Extract a fresh copy of the release ZIP." }
    return ,$bytes
}

# Writes every change (Path, Old, New) after a backup of the old bytes. On a failure, puts the old files back.
# $target is an optional plugin to write first.
function Save-Files($changes, $suffix, $target, [byte[]]$pluginBytes) {
    $written = [System.Collections.Generic.List[string]]::new()
    $attempted = [System.Collections.Generic.List[object]]::new()
    try {
        if ($target) {
            $written.Add($target)
            Set-Remote $target $pluginBytes $suffix -Plugin
        }
        foreach ($change in $changes) {
            if ($null -eq $change.Old) { continue }
            $written.Add("$($change.Path).bak-$suffix")
            Set-Remote "$($change.Path).bak-$suffix" $change.Old $suffix
        }
        foreach ($change in $changes) {
            $written.Add($change.Path)
            $attempted.Add($change)
            Set-Remote $change.Path $change.New $suffix
        }
    } catch {
        $failure = $_
        if ($script:Ps5) {
            # After a broken transfer this connection can be dead or one reply behind. Use a new one.
            try { Open-Ps5Ftp } catch { Write-Warning 'Could not connect to the PS5 again.' }
        }
        $attempted.Reverse()
        foreach ($change in $attempted) {
            try {
                if ($null -ne $change.Old) { Set-Remote $change.Path $change.Old $suffix }
                elseif ($null -ne (Get-Remote $change.Path)) { Remove-Remote $change.Path }
            } catch { Write-Warning "Restore failed for $($change.Path). Backup suffix: .bak-$suffix" }
        }
        if ($script:Ps5) {
            foreach ($path in $written) { try { Remove-Remote "${path}.flint-$suffix.tmp" } catch { } }
        }
        throw $failure
    }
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
        $Servers = $Utf8.GetBytes("EU LCE|$Server|$ServerPort`nEU LCE Battle|$Server|${ServerPort}|mg=1`nEU LCE Tumble|$Server|${ServerPort}|mg=2`nEU LCE Glide|$Server|${ServerPort}|mg=3`n")
        $Account = $Utf8.GetBytes("$Server`n$ServerPort`nhttps://${Server}:$ServerPort/v1/auth`n$identity`n")
        $Ini = $Utf8.GetBytes((Convert-Ini $iniText $target))
    }
    $changes = @(foreach ($path in $paths) {
        if (-not (Test-SameBytes $old[$path] $updated[$path])) {
            [pscustomobject]@{ Path = $path; Old = $old[$path]; New = $updated[$path] }
        }
    })
    Write-Host 'Uploading the verified plugin...'
    Save-Files $changes $suffix $target $pluginBytes
    if ($changes.Count) { Write-Host "Configuration backup suffix: .bak-$suffix" }
}

# Puts the loader into Payload Manager and appends it to the autoload list. Other lines are kept.
function Install-Autoload([byte[]]$loaderBytes, $suffix) {
    $listed = Get-Remote $Autoload
    $text = if ($null -ne $listed) { $Latin1.GetString($listed) } else { '' }
    $present = @($text -split "`n" | ForEach-Object { $_.Trim() } |
        Where-Object { $_ -ceq $AutoloadEntry -or $_.EndsWith('ps4plugins.elf') }).Count
    $separator = if ($text.Length -and $text[-1] -ne [char]10) { "`n" } else { '' }
    $updated = $Latin1.GetBytes("$text$separator$AutoloadEntry`n")
    if (-not $present -and $updated.Length -gt 4095) {
        throw 'The Payload Manager autoload list is full. Remove an entry you do not need and retry.'
    }
    Ensure-Directory "$Pldmgr/payloads"
    Ensure-Directory "$Pldmgr/payloads/local"
    Ensure-Directory $LoaderDir
    $path = "$LoaderDir/ps4plugins.elf"
    $old = Get-Remote $path
    $changes = @(
        if (-not (Test-SameBytes $old $loaderBytes)) { [pscustomobject]@{ Path = $path; Old = $old; New = $loaderBytes } }
        if (-not $present) {
            [pscustomobject]@{ Path = $Autoload; Old = $listed; New = $updated }
        }
    )
    Save-Files $changes $suffix
}

# Returns the log, empty if there is none yet. The loader makes its folder on its first start.
function Read-LoaderLog {
    if (-not (Test-Directory $LoaderLog.Substring(0, $LoaderLog.LastIndexOf('/')))) { return '' }
    $bytes = Get-Remote $LoaderLog
    if ($null -eq $bytes) { return '' }
    return $Latin1.GetString($bytes)
}

# Sends the loader to the ELF loader. A second copy exits by itself; its log says which case happened.
function Start-Loader([byte[]]$loaderBytes) {
    $before = $null
    try { $before = Read-LoaderLog } catch { }
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        if (-not $client.ConnectAsync($script:ConsoleAddress, $ElfPort).Wait(10000)) { throw 'timeout' }
        $stream = $client.GetStream()
        $stream.WriteTimeout = 10000
        $stream.Write($loaderBytes, 0, $loaderBytes.Length)
        $client.Client.Shutdown([System.Net.Sockets.SocketShutdown]::Send)
        $stream.ReadTimeout = 2000
        try { $buffer = [byte[]]::new(4096); while ($stream.Read($buffer, 0, $buffer.Length) -gt 0) { } }
        catch [System.IO.IOException] { }
    } catch {
        throw "The plugin is installed, but the loader could not be sent to the ELF loader on port $ElfPort. Run your jailbreak again, then run this installer again."
    } finally { $client.Dispose() }
    if ($null -ne $before) {
        foreach ($attempt in 1..10) {
            try { $log = Read-LoaderLog } catch { break }
            $new = if ($log.Length -gt $before.Length) { $log.Substring($before.Length) } else { '' }
            if ($new.Contains('another ps4plugins daemon')) { return 'The plugin loader was already running; no second copy was started.' }
            if ($new.Contains('ps4plugins daemon starting')) { return 'The plugin loader is running.' }
            Start-Sleep -Milliseconds 500
        }
    }
    return 'The plugin loader was sent, but its start could not be confirmed.'
}

function Set-Ps5Loader([byte[]]$loaderBytes) {
    if (-not (Test-Directory $Pldmgr)) {
        Write-Host (Start-Loader $loaderBytes)
        Write-Host 'No Payload Manager found, so the loader will NOT start by itself. Run this installer again after every PS5 restart, before you start Minecraft.'
        return
    }
    try { Install-Autoload $loaderBytes ([Guid]::NewGuid().ToString('N').Substring(0, 12)) }
    catch {
        Write-Warning 'The plugin is installed, but its loader is not. Run this installer again.'
        throw
    }
    Write-Host (Start-Loader $loaderBytes)
    $config = Get-Remote "$Pldmgr/pldmgr_config.txt"
    if ($null -ne $config -and ($Latin1.GetString($config) -split '\s+') -ccontains 'AUTOLOAD_ENABLED=1') {
        Write-Host 'Payload Manager starts the loader after each jailbreak.'
    } else {
        Write-Host 'Turn on Autoload in Payload Manager, or the loader will not start after your next jailbreak.'
    }
}

function Confirm-Yes($question, $refusal) {
    if ((Read-Host "$question [y/N]").Trim() -notin @('y', 'yes')) { throw $refusal }
}

function Get-CurrentPlugin($kind) {
    Write-Host "Checking GitHub for the current official $kind plugin build..."
    $official = Get-OfficialBuild $kind
    $plugin = if ($File) { Read-LocalPlugin $File $official } else { Get-OfficialPlugin $official }
    Write-Host "Verified official build $($official.Build) (SHA-256 $($official.Sha256))."
    return [pscustomobject]@{ Sha256 = $official.Sha256; Bytes = $plugin }
}

try {
    if ($args.Count) { throw 'This installer has no address options.' }
    Write-Host "Flint and Steel installer $Version"
    $certificate = Read-Verified 'lce-account-ca.pem' $CaHash
    if ($DryRun) { $null = Get-CurrentPlugin 'PS4'; exit 0 }
    $found = Find-Console
    $kind = $found.Kind
    $script:ConsoleAddress = $found.Address
    Write-Host "Using the $kind at $($found.Address)."
    if ($kind -eq 'PS5') { $loaderBytes = Read-Verified 'ps5-loader/ps4plugins.elf' $LoaderHash }
    $current = Get-CurrentPlugin $kind
    if ($kind -eq 'PS4' -and (Test-Port $found.Address $ElfPort)) {
        Confirm-Yes "The console at $($found.Address) says it is a PS4, but it also has an ELF loader like a PS5. Is it a PS4?" 'Nothing was installed. On a PS5, use ftpsrv as the FTP server.'
    }
    Confirm-Yes "Close Minecraft on the $kind. Is it closed?" 'Close Minecraft and run the installer again.'
    if ($kind -eq 'PS5') {
        Open-Ps5Ftp
        if (-not (Test-Directory $Pldmgr)) {
            Confirm-Yes "No Payload Manager found. Is the console at $($found.Address) a PS5?" 'Nothing was installed.'
        }
    }
    Install-Plugin $current.Sha256 $current.Bytes $certificate
    if ($kind -eq 'PS5') {
        Set-Ps5Loader $loaderBytes
        Write-Host 'Done. Start Minecraft from the PS5 home screen and choose Update Later.'
    } else {
        Write-Host 'Done. Start Minecraft and choose Update Later if prompted.'
    }
    Write-Host 'Find EU LCE and its minigames under Play Game > Join.'
} catch {
    Write-Host "Install stopped. $($_.Exception.Message)"
    exit 1
} finally {
    if ($script:Ps5) { $script:Ps5.Client.Dispose() }
}
