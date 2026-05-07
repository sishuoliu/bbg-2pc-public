# Bloomberg Desktop API Troubleshooting

Use this when the bridge process is running but Bloomberg requests fail.

## Symptom: `/healthz` Works, `/api/v1/health` Fails

`/healthz` only proves that `bbg2pc-server.exe` is alive. `/api/v1/health`
opens a Bloomberg Desktop API session against `127.0.0.1:8194`, so it can fail
while `/healthz` succeeds.

Check the Desktop API port on the Bloomberg workstation:

```powershell
Test-NetConnection 127.0.0.1 -Port 8194
```

If `TcpTestSucceeded` is `False`, the problem is outside the MCP server:
Bloomberg Desktop API is not currently listening.

## Recovery Steps

1. Confirm Bloomberg Terminal is open and logged in on the workstation.
2. Confirm Desktop API access is enabled for the logged-in Bloomberg user.
3. Wait briefly after Terminal startup; Desktop API can start after the visible
   Terminal UI.
4. Restart the bridge after Bloomberg Desktop API is ready:

```powershell
bbg uninstall windows-task
bbg install windows-task --build --start-now
```

For foreground debugging:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_bloomberg_api_server_from_env.ps1
```

Then run:

```bash
bbg smoke --live
bbg home health
```

## Symptom: `Session Not Started`

The bridge now resets a stale Bloomberg session and retries once when
`SendRequest` reports `Session Not Started`. If the error persists, check
`127.0.0.1:8194` and Bloomberg Terminal login state before changing MCP client
configuration.

## Symptom: Workflow Review Or Entitlement Errors

These errors mean the bridge reached Bloomberg. Preserve the Bloomberg
`responseError`, then resolve the Terminal prompt or use a security and field
that the account is entitled to access.
