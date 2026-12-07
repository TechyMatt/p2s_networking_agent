param(
    [ValidateSet('install', 'start', 'stop', 'restart', 'status', 'routes', 'logs', 'proxy-status', 'proxy-logs', 'browser', 'enable-startup', 'disable-startup', 'keep-alive')]
    [string]$Action = 'status',
    [string]$Distribution = 'Ubuntu-24.04',
    [switch]$InPrivate
)
$ErrorActionPreference = 'Stop'
if ($InPrivate -and $Action -ne 'browser') {
    throw '-InPrivate is only supported with -Action browser.'
}
if ($Distribution -like 'docker-*') {
    throw 'Use a dedicated WSL2 distribution, never a Docker internal distribution.'
}
function Invoke-Wsl {
    param([string[]]$Arguments)
    & wsl.exe --distribution $Distribution --user root --exec @Arguments
    if ($LASTEXITCODE -ne 0) { throw "WSL command failed with exit code $LASTEXITCODE." }
}
function Wait-Proxy {
    $deadline = (Get-Date).AddSeconds(30)
    $detail = 'No HTTP response.'
    do {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $connection = $client.ConnectAsync('127.0.0.1', 8080)
            if (-not $connection.Wait(1000)) {
                throw [System.TimeoutException]::new('Local proxy connection timed out.')
            }
            $stream = $client.GetStream()
            $stream.ReadTimeout = 1000
            $stream.WriteTimeout = 1000
            # A denied CONNECT proves forwarding is ready without contacting an upstream.
            $request = [System.Text.Encoding]::ASCII.GetBytes("CONNECT 127.0.0.1:1 HTTP/1.1`r`nHost: 127.0.0.1:1`r`n`r`n")
            $stream.Write($request, 0, $request.Length)
            $buffer = New-Object byte[] 128
            $length = $stream.Read($buffer, 0, $buffer.Length)
            $response = [System.Text.Encoding]::ASCII.GetString($buffer, 0, $length)
            if ($response -match '^HTTP/1\.[01] 403\b') { return }
            $detail = 'The proxy did not return the expected CONNECT denial.'
        } catch [System.IO.IOException], [System.Net.Sockets.SocketException], [System.TimeoutException], [System.AggregateException] {
            if ($_.Exception -is [System.AggregateException] -and
                $_.Exception.InnerException -isnot [System.Net.Sockets.SocketException]) { throw }
            $detail = $_.Exception.Message
            Write-Verbose "Waiting for Windows-to-WSL proxy forwarding: $detail"
        } finally {
            $client.Dispose()
        }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    throw "Tinyproxy is not reachable through Windows localhost:8080. $detail Check proxy-status, proxy-logs, and WSL localhost forwarding."
}
switch ($Action) {
    'install' {
        $project = Split-Path $PSScriptRoot -Parent
        $linux = (& wsl.exe --distribution $Distribution --user root --exec wslpath -a $project).Trim()
        if ($LASTEXITCODE -ne 0) { throw 'Cannot translate the project path into WSL.' }
        Invoke-Wsl -Arguments @('bash', "$linux/scripts/install_wsl.sh")
    }
    'status' {
        Invoke-Wsl -Arguments @('systemctl', 'is-active', 'p2s-vpn.service')
        Invoke-Wsl -Arguments @('/usr/bin/env', 'PYTHONPATH=/opt/p2s-vpn', 'python3', '-m', 'vpn.health')
        Invoke-Wsl -Arguments @('ip', '-brief', 'address', 'show', 'tun0')
        Write-Output 'Tinyproxy (127.0.0.1:8080):'
        Invoke-Wsl -Arguments @('systemctl', 'is-active', 'p2s-vpn-proxy.service')
        Wait-Proxy
        Write-Output 'HTTP proxy reachable from Windows.'
    }
    'routes' { Invoke-Wsl -Arguments @('ip', '-4', 'route', 'show', 'dev', 'tun0') }
    'logs' { Invoke-Wsl -Arguments @('journalctl', '-u', 'p2s-vpn.service', '-n', '60', '--no-pager') }
    'proxy-status' { Invoke-Wsl -Arguments @('systemctl', '--no-pager', '--full', 'status', 'p2s-vpn-proxy.service') }
    'proxy-logs' { Invoke-Wsl -Arguments @('journalctl', '-u', 'p2s-vpn-proxy.service', '-n', '60', '--no-pager') }
    'browser' {
        Invoke-Wsl -Arguments @('/usr/bin/env', 'PYTHONPATH=/opt/p2s-vpn', 'python3', '-m', 'vpn.health')
        Invoke-Wsl -Arguments @('systemctl', 'is-active', 'p2s-vpn-proxy.service')
        Wait-Proxy
        $browser = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) |
            Where-Object { $_ } |
            ForEach-Object { Join-Path $_ 'Microsoft\Edge\Application\msedge.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } |
            Select-Object -First 1
        if (-not $browser) { throw 'Microsoft Edge was not found. Configure another browser to use HTTP proxy 127.0.0.1:8080 for HTTP and HTTPS.' }
        $profile = Join-Path $env:LOCALAPPDATA 'P2S VPN\Edge'
        $browserArguments = @(
            "--user-data-dir=`"$profile`"",
            '--proxy-server=http://127.0.0.1:8080',
            '--disable-quic',
            '--no-first-run'
        )
        if ($InPrivate) { $browserArguments += '--inprivate' }
        Start-Process -FilePath $browser -ArgumentList ($browserArguments + 'about:blank')
        if ($InPrivate) {
            Write-Output 'Opened an InPrivate window in the separate VPN proxy browser profile. Windows system proxy settings were not changed.'
        } else {
            Write-Output 'Opened the separate VPN proxy browser profile. Windows system proxy settings were not changed.'
        }
    }
    'keep-alive' {
        $directory = Join-Path $env:LOCALAPPDATA 'P2S VPN'
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
        $log = Join-Path $directory 'startup.log'
        "Starting WSL keep-alive at $(Get-Date -Format o)." | Set-Content -LiteralPath $log
        & wsl.exe --distribution $Distribution --user root --exec /bin/sleep infinity 2>&1 |
            Out-File -LiteralPath $log -Append
        if ($LASTEXITCODE -ne 0) { throw "WSL keep-alive failed with exit code $LASTEXITCODE. See $log." }
    }
    'enable-startup' {
        $taskName = 'P2S VPN - WSL'
        $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        $script = Join-Path $PSScriptRoot 'wsl_vpn.ps1'
        $arguments = "-NoProfile -WindowStyle Hidden -File `"$script`" -Action keep-alive -Distribution `"$Distribution`""
        $taskAction = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $arguments
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity
        $principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger $trigger -Principal $principal -Settings $settings -Description 'Keep the dedicated WSL distribution running; systemd starts the independent VPN.' -Force | Out-Null
        Start-ScheduledTask -TaskName $taskName
        Write-Output 'Enabled VPN startup at Windows sign-in and WSL keep-alive.'
    }
    'disable-startup' {
        Stop-ScheduledTask -TaskName 'P2S VPN - WSL'
        Unregister-ScheduledTask -TaskName 'P2S VPN - WSL' -Confirm:$false
    }
    default {
        Invoke-Wsl -Arguments @('systemctl', $Action, 'p2s-vpn.service')
        if ($Action -in @('start', 'restart')) {
            Invoke-Wsl -Arguments @('systemctl', 'start', 'p2s-vpn-proxy.service')
            Wait-Proxy
        }
    }
}
