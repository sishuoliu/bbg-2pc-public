# Remote CLI Examples

Run these on a non-Bloomberg machine. The CLI connects to the Bloomberg server
on a Bloomberg workstation through SSH and exposes it locally at
`http://127.0.0.1:18787`.

For agents, prefer the private default config file so commands work without
per-process token exports. When SSH can read the workstation server env, create
the client config without printing or manually entering the token:

```bash
bbg init ssh-client \
  --ssh-target <bloomberg-workstation-alias> \
  --from-remote-server-env 'C:\path\to\bbg-2pc\build\runtime\server.env'
```

If you need to edit config manually, keep it in the private default path:

```bash
mkdir -p ~/.config/bbg-2pc
cp client.env.example ~/.config/bbg-2pc/client.env
chmod 600 ~/.config/bbg-2pc/client.env
```

Print the tunnel command without starting it:

```bash
bbg2pc home ssh-command
```

Check process and Desktop API health:

```bash
bbg2pc home health
```

Run request/response data pulls:

```bash
bbg2pc home bdp "AAPL US Equity" "PX_LAST,PX_VOLUME"
bbg2pc home bdh "AAPL US Equity" "PX_LAST" --start 2026-04-01 --end 2026-04-24
bbg2pc home bds "SPX Index" "INDX_MEMBERS"
bbg2pc home bars "AAPL US Equity" --start "2026-04-24T13:30:00Z" --end "2026-04-24T14:00:00Z"
bbg2pc home ticks "AAPL US Equity" "TRADE" --start "2026-04-24T13:30:00Z" --end "2026-04-24T13:31:00Z"
```

Use convenience wrappers:

```bash
bbg2pc home index-members "SPX Index"
bbg2pc home etf-holdings "SPY US Equity"
bbg2pc home chain "ES1 Index" --field FUT_CHAIN
bbg2pc home bond-analytics "US91282CKV27 Govt"
```

Use lower-level Bloomberg request pass-through:

```bash
bbg2pc home services
bbg2pc home schema --service //blp/refdata --request-type ReferenceDataRequest
bbg2pc home request --service //blp/refdata --type ReferenceDataRequest --payload '{"securities":["AAPL US Equity"],"fields":["PX_LAST"]}'
```

Watch realtime market data as JSON lines:

```bash
bbg2pc home watch "EURUSD Curncy" "BID,ASK" --route stream --max-events 5
bbg2pc home watch "EURUSD Curncy" "BID,ASK" --route subscribe --max-events 5
```

If another process already owns the tunnel, skip tunnel management:

```bash
bbg2pc home --no-tunnel --base-url http://127.0.0.1:18787 health
```

Run the MCP server for agents:

```bash
bbg-mcp
```

The MCP server reads the same `~/.config/bbg-2pc/client.env` file as the CLI.
