# Public Gateway Deployment

`bbg-2pc` is designed to keep Bloomberg Desktop API access local to the
Bloomberg workstation. Public network exposure is an advanced deployment mode
and is not part of the core runtime.

Do not expose `bbg2pc-server.exe` or `bbg-mcp-http` directly to the public
internet. Use a gateway that adds TLS, authentication, authorization, rate
limits, and operational logging controls.

## Recommended Shape

```text
remote client / MCP host
  -> HTTPS gateway with auth and allowlist
  -> reverse SSH tunnel endpoint on the gateway
  -> outbound SSH session from the Bloomberg workstation
  -> 127.0.0.1:<bridge-port> on the Bloomberg workstation
  -> bbg2pc-server.exe
  -> Bloomberg Desktop API on 127.0.0.1:8194
```

The Bloomberg workstation should not require inbound firewall rules. It opens
an outbound SSH connection to a gateway that you control.

## Minimum Gateway Requirements

- HTTPS/TLS termination.
- Authentication in front of every request, such as OAuth, mTLS, Basic Auth
  with strong credentials, or a private access platform.
- Authorization limited to the intended users and systems.
- IP allowlisting or private network access where possible.
- Rate limiting and request-size limits.
- Logs that do not record `Authorization` headers, `BBG_API_TOKEN`,
  `client.env`, `server.env`, or raw Bloomberg payloads.
- A documented token rotation and incident response path.

This project does not grant Bloomberg data rights. Public gateway operators are
responsible for Bloomberg license, entitlement, and redistribution compliance.

## Bloomberg Workstation

Run the bridge locally and keep it bound to localhost:

```powershell
.\.venv\Scripts\bbg.exe init server-env --path build\runtime\server.env
.\.venv\Scripts\bbg.exe install windows-task --env-file build\runtime\server.env --build --start-now
```

If scheduled tasks are unavailable, run the bridge in a foreground session:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start_bloomberg_api_server_from_env.ps1 -EnvFile .\build\runtime\server.env
```

Open an outbound reverse tunnel to the gateway:

```powershell
ssh -N -R 127.0.0.1:18787:127.0.0.1:8787 <gateway-user>@<gateway-host>
```

Use the actual bridge port if you changed `BBG_API_PORT` in `server.env`.

## Gateway

Configure your reverse proxy to accept HTTPS traffic and proxy only to the
gateway-local tunnel endpoint:

```text
https://<public-hostname>  ->  http://127.0.0.1:18787
```

Keep the tunnel endpoint bound to `127.0.0.1` on the gateway. Do not bind it to
`0.0.0.0`.

Gateway-specific configuration is intentionally not shipped as a default
runtime. Common choices include Caddy, Nginx, Cloudflare Tunnel with Access,
private overlay-network access, or a company-managed zero-trust gateway. Pick
the option that fits your security and compliance environment.

## Client Configuration

Configure the client to use the gateway URL and bridge token in a private
client env file. Do not pass the real token as a shell argument:

```bash
mkdir -p ~/.config/bbg-2pc
cp client.env.example ~/.config/bbg-2pc/client.env
chmod 600 ~/.config/bbg-2pc/client.env
$EDITOR ~/.config/bbg-2pc/client.env
```

Set these private config values in the file:

```text
BBG_API_BASE_URL=https://<public-hostname>
BBG_API_TOKEN=<same-token-as-server>
BBG_NO_TUNNEL=1
```

Then verify through the gateway:

```bash
bbg config doctor --live
bbg home bdp "AAPL US Equity" "PX_LAST" --update
```

Do not paste real tokens into issue reports, chat transcripts, docs, CLI
arguments, or shell history that will be shared.

## MCP HTTP Transport

The optional Streamable HTTP MCP transport is available for local or
gateway-protected deployments, but it should not be exposed directly:

```bash
bbg-mcp-http --host 127.0.0.1 --port 8000
```

If you place MCP HTTP behind a gateway, apply the same TLS, auth, allowlist,
rate-limit, and logging requirements above. Keep stdio MCP as the default for
local agent integrations.

## Operational Checks

- `bbg config doctor --live` succeeds from the client.
- `/healthz` succeeds through the gateway.
- `/api/v1/health` reports `desktopApiConnected: true`.
- A small entitled request succeeds.
- Gateway logs do not contain tokens or raw Bloomberg payloads.
- Token rotation has been tested.
- The bridge remains bound to `127.0.0.1` on the Bloomberg workstation.
