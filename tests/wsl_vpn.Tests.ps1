$launcher = Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\wsl_vpn.ps1'
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($launcher, [ref]$null, [ref]$parseErrors)
if ($parseErrors.Count) { throw "Launcher parse errors: $parseErrors" }
$dispatch = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.SwitchStatementAst]
}, $false)
$browserBody = ($dispatch.Clauses | Where-Object { $_.Item1.Value -eq 'browser' }).Item2.Extent.Text
$browserAction = [scriptblock]::Create($browserBody.Substring(1, $browserBody.Length - 2))
$routesBody = ($dispatch.Clauses | Where-Object { $_.Item1.Value -eq 'routes' }).Item2.Extent.Text
$routesAction = [scriptblock]::Create($routesBody.Substring(1, $routesBody.Length - 2))

Describe 'VPN routes action' {
    function Invoke-Wsl { param([string[]]$Arguments) }
    Mock Invoke-Wsl { '10.70.0.0/16 dev tun0' }

    It 'shows installed IPv4 routes on the VPN interface' {
        & $routesAction | Should Be '10.70.0.0/16 dev tun0'
        Assert-MockCalled Invoke-Wsl -Times 1 -Exactly -Scope It -ParameterFilter {
            ($Arguments -join ' ') -eq 'ip -4 route show dev tun0'
        }
    }
}

Describe 'VPN browser launcher' {
    function Invoke-Wsl {}
    function Wait-Proxy {}
    Mock Invoke-Wsl {}
    Mock Wait-Proxy {}
    Mock Test-Path { $true }
    Mock Start-Process {}

    It 'keeps normal browser launches out of InPrivate mode' {
        $InPrivate = $false
        & $browserAction
        Assert-MockCalled Start-Process -Times 1 -Exactly -Scope It -ParameterFilter {
            $ArgumentList -notcontains '--inprivate' -and
            $ArgumentList -contains '--proxy-server=http://127.0.0.1:8080' -and
            $ArgumentList -contains '--disable-quic' -and
            $ArgumentList -contains 'about:blank'
        }
    }

    It 'adds InPrivate without removing the VPN proxy or separate profile' {
        $InPrivate = $true
        & $browserAction
        Assert-MockCalled Start-Process -Times 1 -Exactly -Scope It -ParameterFilter {
            $ArgumentList -contains '--inprivate' -and
            $ArgumentList -contains '--proxy-server=http://127.0.0.1:8080' -and
            $ArgumentList -contains '--disable-quic' -and
            ($ArgumentList | Where-Object { $_ -like '--user-data-dir=*P2S VPN\Edge*' })
        }
    }

    It 'rejects InPrivate on non-browser actions before invoking WSL' {
        { & $launcher -Action status -InPrivate } | Should Throw '-InPrivate is only supported with -Action browser.'
        Assert-MockCalled Invoke-Wsl -Times 0 -Exactly -Scope It
    }
}
