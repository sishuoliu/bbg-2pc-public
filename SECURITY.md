# Security Policy

## Supported Versions

Security fixes are prepared against the current `main` branch unless a release
branch is explicitly maintained.

## Reporting A Vulnerability

Report security issues privately through GitHub Security Advisories:

https://github.com/sishuoliu/bbg-2pc-public/security/advisories/new

Pre-release TODO: before making the repository public, enable GitHub private
vulnerability reporting or confirm that the advisory form above is available.
Do not file public issues that include credentials, private hostnames,
Bloomberg response payloads, or exploit details.

Include:

- affected version or commit;
- operating system and deployment mode;
- whether the bridge was bound to localhost or another interface;
- redacted reproduction steps;
- redacted logs without `BBG_API_TOKEN`, private keys, env files, or raw
  proprietary Bloomberg payloads.

## Secrets And Private Data

Never commit:

- `BBG_API_TOKEN` or any other API token;
- `client.env`, `server.env`, `.env`, or profile env files;
- SSH private keys or identity files;
- generated logs, cache files, support bundles, or runtime state;
- raw Bloomberg payloads unless your license and workflow explicitly allow it.

If a secret was committed, rotate it. Removing it in a later commit is not
enough before public release.

## Bloomberg Data And Entitlements

This project does not grant Bloomberg data rights. Users must already have
Bloomberg Terminal/Desktop API access and the required data entitlements. Do not
use this project to redistribute Bloomberg data to unauthorized users, systems,
or public artifacts.

This project is not affiliated with, endorsed by, or sponsored by Bloomberg L.P.

## Deployment Boundaries

Recommended production shape:

- keep Bloomberg Desktop API local to the Bloomberg workstation;
- bind `bbg2pc-server.exe` to `127.0.0.1`;
- access it remotely through SSH local port forwarding;
- use bearer-token auth for bridge API calls;
- keep client/server env files private and filesystem-restricted.

Do not expose the bridge port directly to the public internet.
