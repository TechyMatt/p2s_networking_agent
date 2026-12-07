# Standalone Azure P2S VPN for WSL2

This repository owns the Azure VPN hub/DNS infrastructure, a native OpenVPN
client running in WSL2, and a loopback-only Tinyproxy forward proxy for Windows
browsers.

## Architecture guide

The [PowerPoint guide](docs/P2S-VPN-Private-Endpoint-Guide.pptx) and
[PDF companion](docs/P2S-VPN-Private-Endpoint-Guide.pdf) cover the standalone
WSL2 architecture, private storage deployment, and Foundry/Fabric
private-endpoint access. They distinguish client access from service outbound
networking and explain the Windows/WSL network boundary. Windows browsers can
opt into the local forward proxy described below.
Service-specific prerequisites and Microsoft Learn sources are included.
Foundry and Fabric resources are not provisioned by this repository.

## Prerequisites

- WSL2 with a dedicated Ubuntu 24.04 distribution, systemd, and `/dev/net/tun`.
- Python 3 inside Ubuntu for pre-installation configuration validation.
- An existing Azure OpenVPN certificate-authenticated P2S gateway and downloaded
  profile containing the client certificate/private key.
- Nonoverlapping WSL, LAN, Azure VNet/peering, and P2S client address ranges.
- Routes and gateway transit for each destination VNet, and a DNS Private
  Resolver inbound endpoint reachable through the VPN.

From PowerShell, install Ubuntu if needed:

```powershell
wsl --install --distribution Ubuntu-24.04 --no-launch
```

The installer configures systemd-resolved and WSL's resolver-file generation in the selected distribution;
use a dedicated distribution rather than changing an unrelated development setup.

## Configure and install

Copy [config/vpn.example.json](config/vpn.example.json) to ignored
`config/vpn.json`, then set the public VPN gateway IP, approved private CIDRs,
private resolver IP, and DNS routing suffixes. Put your existing complete OpenVPN
profile in ignored `config/client.ovpn`. Keep both files out of source control.
Never put private keys in the example file.

Install and start:

```powershell
.\scripts\wsl_vpn.ps1 -Action install
.\scripts\wsl_vpn.ps1 -Action start
.\scripts\wsl_vpn.ps1 -Action status
.\scripts\wsl_vpn.ps1 -Action enable-startup
```

The installer validates the source settings and OpenVPN profile before changing
the system. It installs Linux packages including Tinyproxy, copies VPN code into `/opt/p2s-vpn`,
protects the profile/settings under `/etc/p2s-vpn` with root-only permissions,
and enables `p2s-vpn.service` and `p2s-vpn-proxy.service`. It masks the package's
default `tinyproxy.service` so an unintended default listener cannot start.
If that default service is already running, installation stops for explicit
administrator review rather than replacing it. The VPN-specific proxy uses
[config/tinyproxy.conf](config/tinyproxy.conf), installed as
`/etc/tinyproxy/p2s-vpn.conf`. It does not start the VPN until explicitly asked.
Re-run installation after intentional source/configuration changes, then restart.
An independent boot-time upstream DNS unit restores WSL's host-provided resolver
on its normal network interface so public DNS remains usable after WSL restarts.

`enable-startup` registers the current Windows user's sign-in task and starts a
WSL keep-alive process. systemd starts the VPN when the distribution boots. This
is **startup after Windows sign-in**, not a machine-wide pre-login service.
Systemd services alone do not keep a WSL distribution alive. The keep-alive uses
negligible CPU but leaves WSL memory allocated while running.

Other actions: `stop`, `restart`, `routes`, `logs`, `proxy-status`, `proxy-logs`, `browser`,
and `disable-startup`.
Stopping the VPN intentionally leaves the private destination firewall rules in
place and stops its proxy. Starting/restarting the VPN also starts/restarts the
proxy, which waits for `CONNECTED,SUCCESS` before opening its listener.
The PowerShell start/restart/browser actions also wait up to 30 seconds for an
actual local proxy response: WSL's Windows localhost relay can lag behind the
Linux service. Status checks verify that Windows can reach the proxy too.
Removing the startup task does not stop or disable either service.

## Check VPN status and routes

Run these commands from PowerShell in this repository. If you installed into a
different distribution, pass `-Distribution <name>` to the script and replace
`Ubuntu-24.04` in the direct WSL commands.

### Connection status and logs

```powershell
.\scripts\wsl_vpn.ps1 -Action status
.\scripts\wsl_vpn.ps1 -Action logs
.\scripts\wsl_vpn.ps1 -Action proxy-status
.\scripts\wsl_vpn.ps1 -Action proxy-logs
```

Healthy output includes `active`, `VPN is CONNECTED,SUCCESS.`, and a `tun0`
client address. A running service or an existing interface alone is not proof
of a connected VPN. `UNKNOWN` in `ip -brief` interface output is normal for a
TUN device; use the OpenVPN health result instead.

### Installed routes and destination lookup

```powershell
# Routes currently installed on the VPN interface.
.\scripts\wsl_vpn.ps1 -Action routes

# Equivalent direct WSL command.
wsl --distribution Ubuntu-24.04 --exec ip -4 route show dev tun0

# All IPv4 routes, including the public internet default route.
wsl --distribution Ubuntu-24.04 --exec ip -4 route show

# Replace this example with the actual private endpoint or resolver IPv4 address.
$PrivateIp = '10.0.0.4'
wsl --distribution Ubuntu-24.04 --exec ip -4 route get $PrivateIp

# Private resolver and DNS suffixes assigned to the tunnel.
wsl --distribution Ubuntu-24.04 --exec resolvectl status tun0
```

A configured private destination should select `dev tun0`; `via` is the tunnel
gateway and `src` is the VPN client's address. The `proto kernel scope link`
route for the tunnel subnet is normal. Public internet traffic should retain
the normal WSL default route, not a default route through `tun0`.

These are **installed routes, not automatically learned routes**: the client
uses OpenVPN `--route-nopull` and installs only the explicit `private_cidrs`
allowlist. To inspect what the gateway advertised at the most recent connection
in the current WSL boot:

```powershell
wsl --distribution Ubuntu-24.04 --user root --exec journalctl -u p2s-vpn.service -b --grep=PUSH_REPLY -n 1 --no-pager -o cat
```

The `PUSH_REPLY` message contains gateway-advertised `route` entries, but their
presence does not mean they were installed. Use `ip -4 route show dev tun0` and
the destination lookup above as the authoritative checks. No matching journal
entry can mean the connection message is unavailable in the current boot's
retained logs; check status and the general VPN logs separately. Adding a newly
advertised destination still requires deliberately updating `private_cidrs`,
reinstalling, and restarting.

If already inside Ubuntu WSL, the equivalent network checks are
`ip -4 route show dev tun0`, `ip -4 route get <private-ip>`, and
`resolvectl status tun0`. These describe WSL networking, not native Windows
routes or Windows browser connectivity.

## Use a Windows browser through the VPN

Tinyproxy listens only on **127.0.0.1:8080 inside WSL**. Windows accesses that
listener through WSL localhost forwarding. It is not a reverse proxy, a LAN
proxy, or a machine-wide Windows VPN.

After installation, start the VPN and open the dedicated Microsoft Edge profile:

```powershell
.\scripts\wsl_vpn.ps1 -Action start
.\scripts\wsl_vpn.ps1 -Action status
.\scripts\wsl_vpn.ps1 -Action browser
```

For an Edge InPrivate window through the same proxy, add `-InPrivate`:

```powershell
.\scripts\wsl_vpn.ps1 -Action browser -InPrivate
```

Without the switch, the dedicated browser profile opens normally.
`-InPrivate` is only valid with `-Action browser`. InPrivate session cookies and
browsing history are cleared when all InPrivate windows close; downloaded files
and saved favorites remain. It does not anonymize traffic or override managed
browser policies that disable InPrivate mode.

The launcher uses a separate profile under `%LOCALAPPDATA%\P2S VPN\Edge`,
sets `--proxy-server=http://127.0.0.1:8080`, and disables QUIC for that instance.
It does not change Windows system proxy settings or your normal Edge profile.
Sign in separately in the dedicated profile as needed. For another browser, configure
an HTTP proxy at `127.0.0.1`, port `8080`, for **both HTTP and HTTPS**; do not
configure a direct fallback for private service URLs.

The proxy resolves service hostnames inside WSL using the existing split DNS.
For HTTPS it tunnels encrypted traffic with CONNECT on port 443: normal
hostname/certificate validation remains enabled, with no TLS interception or
custom root certificate. CONNECT to other ports is intentionally denied.
Public websites and authentication endpoints use WSL's normal internet route;
only configured private CIDRs use `tun0`. Browser WebRTC/UDP and applications
that ignore proxy settings are outside this HTTP/HTTPS proxy's scope.

Test from Windows PowerShell, replacing the example hostname:

```powershell
$Endpoint = 'https://your-account.blob.core.windows.net/'
curl.exe --proxy http://127.0.0.1:8080 --noproxy "localhost,127.0.0.1" --connect-timeout 10 --max-time 30 --head $Endpoint
```

A service response such as HTTP 400/401/403 can demonstrate HTTPS transport, but
not successful application authorization. First confirm the hostname resolves
to the approved endpoint IP inside WSL, then test an authenticated operation.
Do not use `--insecure` or a public-IP website as proof of the private path.

For a controlled negative test, stop the VPN, confirm the proxy connection fails,
then restart and repeat successfully. This interrupts other VPN consumers too.
Existing private-destination firewall rules continue to reject off-tunnel
traffic. During an OpenVPN reconnect the service process can remain running;
the proxy is not a per-request VPN-health gate. Service-side public access
restrictions remain necessary to prevent access via a public endpoint, including
if DNS unexpectedly resolves a service to a public address.

If Windows cannot reach `127.0.0.1:8080`, check `proxy-status`, the WSL listener
with `ss -ltn`, and [WSL localhost networking](https://learn.microsoft.com/windows/wsl/networking).
Do not work around connectivity problems by exposing the proxy on `0.0.0.0`
or enabling LAN access. Loopback access is available to other local processes;
it is not authentication between Windows users.

## Deploy to private storage

Run Azure CLI, AzCopy, or deployment scripts **inside this WSL distribution**.
The tunnel is not a Windows VPN and does not automatically route native Windows
applications or other machines.

```powershell
wsl --distribution Ubuntu-24.04 --exec bash
```

Inside Linux, after installing the desired deployment tools separately:

```bash
nslookup <account>.blob.core.windows.net
az login --use-device-code
az storage blob upload-batch --account-name <account> \
  --destination <container> --source /mnt/c/Dev/my-app/dist \
  --auth-mode login --overwrite
```

The storage name must resolve to its private endpoint IP. Use the normal service
hostname for TLS, not a raw IP or a manually substituted `privatelink` hostname.
Link the relevant private DNS zones to the resolver VNet. Blob uses
`privatelink.blob.core.windows.net`; ADLS Gen2 commonly needs both `blob` and `dfs`;
Azure Files has a separate `file` endpoint. Private connectivity does not replace
data-plane RBAC, share authentication, or an approved private endpoint connection.

Azure CLI is not installed by the VPN installer. Public HTTPS and public DNS
remain available for Entra authentication, management APIs, and package updates.
The VPN uses split routing, not forced-tunnel internet egress.

## Networking and isolation contract

- Only configured IPv4 private CIDRs are routed into `tun0`; pushed default routes
  and profile route directives do not expand that allowlist.
- Selected DNS suffixes use Azure's private resolver; other names use the normal
  Linux resolver. Include normal service suffixes, not only `privatelink` names.
- A dedicated `P2S_VPN` OUTPUT chain rejects configured private destinations if
  their egress interface is not `tun0`, including after service stop. Existing
  host chains/policies are not flushed. Rules survive VPN restarts, not a WSL
  shutdown; enabled service startup installs them before connecting again.
- This is a private-destination kill switch, not a full internet sandbox.
  Applications can access public internet destinations.
  Configured private CIDRs are protected for all locally generated traffic in
  the WSL network environment; do not overlap its own connected subnet.
- The client supports IPv4 private endpoints. IPv6 and forwarding Windows/other
  hosts through WSL are not configured. Do not rely on this service as an IPv6
  or general-purpose isolation boundary.
- Removed CIDRs remain blocked until an administrator deliberately removes the
  corresponding old `P2S_VPN` rule. The installer never silently opens old routes.
- Tinyproxy runs as the non-root `tinyproxy` account. Its outbound requests use
  the same routes, split DNS, and private-destination firewall as other WSL
  processes. Only its VPN-health startup check runs as root.

When adding private endpoint subnets, deliberately update `private_cidrs` and
DNS suffixes, reinstall, and restart the VPN.

## Azure infrastructure and certificates

[infra/main.bicep](infra/main.bicep) deploys the VPN gateway, hub VNet, DNS resolver,
and private DNS zone. No Azure resources are deleted or redeployed by local
installation. Gateway/resolver resources continue to incur Azure charges.

For a new deployment, install [requirements.txt](requirements.txt), generate
certificates with `python -m scripts.create_certificates --directory <protected-directory>`,
and prepare parameters with `python -m scripts.prepare_deployment --directory <protected-directory>`.
Those commands refuse to overwrite existing material. Keep the protected directory
outside source control and sync folders. For an existing gateway, reuse its
certificates; replacing or revoking them can interrupt authorized clients.

## Validation and troubleshooting

```powershell
python -m unittest discover -s tests -v
Invoke-Pester -Script .\tests\wsl_vpn.Tests.ps1
.\scripts\wsl_vpn.ps1 -Action status
.\scripts\wsl_vpn.ps1 -Action logs
```

Health requires OpenVPN management state `CONNECTED,SUCCESS`, not merely a TUN
device. Inspect Linux routes with `ip route show dev tun0` and split DNS with
`resolvectl status tun0`. Test a known private endpoint over verified HTTPS.
To test fail-closed behavior, stop only this VPN service, confirm the endpoint
is unreachable and private routes are gone, then restart and verify recovery.
Never log profile contents, certificate keys, or Azure access tokens.
