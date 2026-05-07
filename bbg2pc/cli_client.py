from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import nullcontext
from typing import Any, Callable, Iterable, Mapping

from bbg2pc.client import BloombergHttpClient
from bbg2pc.config import load_client_env_defaults
from bbg2pc.history_checks import total_return_response_check
from bbg2pc.records import apply_output_format
from bbg2pc.semantics import history_semantics_metadata
from bbg2pc.tunnel import (
    SshTunnelConfig,
    build_ssh_tunnel_command,
    ensure_ssh_tunnel,
    normalize_ssh_options,
)
from bbg2pc.usage_guard import GuardedBloombergClient


def env_first(*names: str, default: str = "", profile: str | None = None) -> str:
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    config_values = load_client_env_defaults(profile)
    for name in names:
        value = config_values.get(name)
        if value:
            return value
    return default


def env_values(*names: str, profile: str | None = None) -> list[str]:
    values = [value for name in names if (value := os.getenv(name))]
    config_values = load_client_env_defaults(profile)
    values.extend(value for name in names if (value := config_values.get(name)))
    return values


def env_bool(*names: str, default: bool = False, profile: str | None = None) -> bool:
    value = env_first(*names, profile=profile)
    if not value:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def default_client_args(profile: str | None = None) -> argparse.Namespace:
    return argparse.Namespace(
        base_url=env_first("BBG_API_BASE_URL", profile=profile),
        api_token=env_first("BBG_API_TOKEN", profile=profile),
        timeout=int(env_first("BBG_API_TIMEOUT", default="30", profile=profile)),
        ssh_target=env_first("BBG_SSH_TARGET", "BBG_SSH_HOST", profile=profile),
        ssh_host=env_first("BBG_SSH_HOST", profile=profile),
        ssh_user=env_first("BBG_SSH_USER", profile=profile),
        ssh_port=int(env_first("BBG_SSH_PORT", default="22", profile=profile)),
        identity_file=env_first("BBG_SSH_IDENTITY_FILE", profile=profile),
        no_tunnel=env_bool("BBG_NO_TUNNEL", "BBG_NO_SSH_TUNNEL", profile=profile),
        local_host=env_first("BBG_TUNNEL_LOCAL_HOST", "BBG_SSH_LOCAL_HOST", default="127.0.0.1", profile=profile),
        local_port=int(env_first("BBG_TUNNEL_LOCAL_PORT", "BBG_SSH_LOCAL_PORT", default="18787", profile=profile)),
        remote_host=env_first("BBG_TUNNEL_REMOTE_HOST", "BBG_SSH_REMOTE_HOST", default="127.0.0.1", profile=profile),
        remote_port=int(env_first("BBG_TUNNEL_REMOTE_PORT", "BBG_SSH_REMOTE_PORT", default="8787", profile=profile)),
        ssh_executable=env_first("BBG_SSH_EXECUTABLE", default="ssh", profile=profile),
        ssh_option=env_values("BBG_SSH_OPTION", "BBG_SSH_OPTIONS", profile=profile),
        tunnel_timeout=float(env_first("BBG_SSH_READY_TIMEOUT", default="10", profile=profile)),
    )


def add_client_global_options(
    parser: argparse.ArgumentParser,
    *,
    suppress_defaults: bool = False,
) -> None:
    def option_default(value: Any) -> Any:
        if suppress_defaults:
            return argparse.SUPPRESS
        return value

    defaults = default_client_args()
    parser.add_argument("--base-url", default=option_default(defaults.base_url))
    parser.add_argument("--api-token", default=option_default(defaults.api_token))
    parser.add_argument("--timeout", type=int, default=option_default(defaults.timeout))
    parser.add_argument("--ssh-target", default=option_default(defaults.ssh_target))
    parser.add_argument("--ssh-host", default=option_default(defaults.ssh_host))
    parser.add_argument("--ssh-user", default=option_default(defaults.ssh_user))
    parser.add_argument("--ssh-port", type=int, default=option_default(defaults.ssh_port))
    parser.add_argument("--identity-file", default=option_default(defaults.identity_file))
    parser.add_argument(
        "--no-tunnel",
        action="store_true",
        default=option_default(defaults.no_tunnel),
        help="Do not auto-open an SSH tunnel.",
    )
    parser.add_argument(
        "--local-host",
        default=option_default(defaults.local_host),
    )
    parser.add_argument(
        "--local-port",
        type=int,
        default=option_default(defaults.local_port),
    )
    parser.add_argument(
        "--remote-host",
        default=option_default(defaults.remote_host),
    )
    parser.add_argument(
        "--remote-port",
        type=int,
        default=option_default(defaults.remote_port),
    )
    parser.add_argument("--ssh-executable", default=option_default(defaults.ssh_executable))
    parser.add_argument(
        "--ssh-option",
        action="append",
        default=option_default(defaults.ssh_option),
    )
    parser.add_argument(
        "--tunnel-timeout",
        type=float,
        default=option_default(defaults.tunnel_timeout),
        help="Seconds to wait for a newly opened tunnel to answer /healthz.",
    )


def build_client_subparsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    *,
    parents: list[argparse.ArgumentParser] | None = None,
) -> None:
    def add_parser(name: str, **kwargs: Any) -> argparse.ArgumentParser:
        kwargs.setdefault("parents", parents or [])
        return subparsers.add_parser(name, **kwargs)

    def add_update_option(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--update",
            action="store_true",
            help="Bypass the local cache, call Bloomberg, and refresh the stored response.",
        )

    def add_output_format_option(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--output-format",
            choices=["raw", "records"],
            default="raw",
            help="Print the raw payload or add a compact records array.",
        )

    health = add_parser("health", help="Check local bridge and Bloomberg Desktop API health")
    health.set_defaults(client_handler=handle_health)

    bdp = add_parser("bdp", help="Run a BDP/reference data request")
    bdp.add_argument("security")
    bdp.add_argument("fields")
    bdp.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    bdp.add_argument("--timeout-seconds", type=int)
    add_update_option(bdp)
    add_output_format_option(bdp)
    bdp.set_defaults(client_handler=handle_bdp)

    bdh = add_parser("bdh", help="Run a BDH/historical data request")
    bdh.add_argument("security")
    bdh.add_argument("fields")
    bdh.add_argument("--start", required=True)
    bdh.add_argument("--end", required=True)
    bdh.add_argument("--periodicity", default="DAILY")
    bdh.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    bdh.add_argument(
        "--adjustment",
        choices=["raw", "split", "split_and_dividend", "terminal_default"],
        help="BDH corporate-action adjustment policy.",
    )
    bdh.add_argument("--timeout-seconds", type=int)
    add_update_option(bdh)
    add_output_format_option(bdh)
    bdh.set_defaults(client_handler=handle_bdh)

    price_history = add_parser("price-history", help="Fetch BDH price history with explicit adjustment")
    price_history.add_argument("security")
    price_history.add_argument("--fields", default="PX_LAST")
    price_history.add_argument("--start", required=True)
    price_history.add_argument("--end", required=True)
    price_history.add_argument("--periodicity", default="DAILY")
    price_history.add_argument("--adjustment", required=True, choices=["raw", "split", "split_and_dividend", "terminal_default"])
    price_history.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    price_history.add_argument("--timeout-seconds", type=int)
    add_update_option(price_history)
    add_output_format_option(price_history)
    price_history.set_defaults(client_handler=handle_price_history)

    corporate_action_audit = add_parser("corporate-action-audit", help="Compare raw/split/split-and-dividend BDH histories")
    corporate_action_audit.add_argument("security")
    corporate_action_audit.add_argument("--fields", default="PX_LAST")
    corporate_action_audit.add_argument("--start", required=True)
    corporate_action_audit.add_argument("--end", required=True)
    corporate_action_audit.add_argument("--periodicity", default="DAILY")
    corporate_action_audit.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    corporate_action_audit.add_argument("--timeout-seconds", type=int)
    add_update_option(corporate_action_audit)
    corporate_action_audit.set_defaults(client_handler=handle_corporate_action_audit)

    total_return_history = add_parser("total-return-history", help="Fetch total-return history using Bloomberg total-return fields")
    total_return_history.add_argument("security")
    total_return_history.add_argument("--field", default="")
    total_return_history.add_argument("--return-type", choices=["gross", "net"], default="gross")
    total_return_history.add_argument("--series", choices=["index", "daily_return"], default="index")
    total_return_history.add_argument("--start", required=True)
    total_return_history.add_argument("--end", required=True)
    total_return_history.add_argument("--periodicity", default="DAILY")
    total_return_history.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    total_return_history.add_argument("--timeout-seconds", type=int)
    add_update_option(total_return_history)
    add_output_format_option(total_return_history)
    total_return_history.set_defaults(client_handler=handle_total_return_history)

    bds = add_parser("bds", help="Run a BDS/bulk data request")
    bds.add_argument("security")
    bds.add_argument("field")
    bds.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    bds.add_argument("--timeout-seconds", type=int)
    add_update_option(bds)
    add_output_format_option(bds)
    bds.set_defaults(client_handler=handle_bds)

    bars = add_parser("bars", help="Run an intraday bars request")
    bars.add_argument("security")
    bars.add_argument("--start", required=True)
    bars.add_argument("--end", required=True)
    bars.add_argument("--event-type", default="TRADE")
    bars.add_argument("--interval", type=int, default=15)
    bars.add_argument("--gap-fill-initial-bar", action="store_true")
    bars.add_argument("--timeout-seconds", type=int)
    add_update_option(bars)
    bars.set_defaults(client_handler=handle_bars)

    ticks = add_parser("ticks", help="Run an intraday ticks request")
    ticks.add_argument("security")
    ticks.add_argument("event_types")
    ticks.add_argument("--start", required=True)
    ticks.add_argument("--end", required=True)
    ticks.add_argument("--timeout-seconds", type=int)
    add_update_option(ticks)
    ticks.set_defaults(client_handler=handle_ticks)

    index_members = add_parser("index-members", help="Fetch index members")
    index_members.add_argument("security")
    index_members.add_argument("--field", default="INDX_MEMBERS")
    index_members.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    index_members.add_argument("--timeout-seconds", type=int)
    add_update_option(index_members)
    add_output_format_option(index_members)
    index_members.set_defaults(client_handler=handle_index_members)

    etf_holdings = add_parser("etf-holdings", help="Fetch ETF holdings")
    etf_holdings.add_argument("security")
    etf_holdings.add_argument("--field", default="ETF_UNDL_HOLDINGS")
    etf_holdings.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    etf_holdings.add_argument("--timeout-seconds", type=int)
    add_update_option(etf_holdings)
    add_output_format_option(etf_holdings)
    etf_holdings.set_defaults(client_handler=handle_etf_holdings)

    chain = add_parser("chain", help="Fetch chain tickers")
    chain.add_argument("security")
    chain.add_argument("--field", default="CHAIN_TICKERS")
    chain.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    chain.add_argument("--timeout-seconds", type=int)
    add_update_option(chain)
    add_output_format_option(chain)
    chain.set_defaults(client_handler=handle_chain)

    bond = add_parser("bond-analytics", help="Fetch common bond analytics fields")
    bond.add_argument("security")
    bond.add_argument("--fields", default="")
    bond.add_argument("--override", action="append", default=[], metavar="FIELD=VALUE")
    bond.add_argument("--timeout-seconds", type=int)
    add_update_option(bond)
    add_output_format_option(bond)
    bond.set_defaults(client_handler=handle_bond_analytics)

    services = add_parser("services", help="List service hints")
    add_update_option(services)
    services.set_defaults(client_handler=handle_services)

    capabilities = add_parser("capabilities", help="List live Bloomberg service capabilities")
    capabilities.add_argument("--service", default="")
    capabilities.add_argument("--services", default="", help="Comma-separated service names.")
    capabilities.add_argument("--timeout-seconds", type=int)
    add_update_option(capabilities)
    capabilities.set_defaults(client_handler=handle_capabilities)

    schema = add_parser("schema", help="Describe a Bloomberg service or request schema")
    schema.add_argument("--service", required=True)
    schema.add_argument("--request-type", default="")
    schema.add_argument("--timeout-seconds", type=int)
    add_update_option(schema)
    schema.set_defaults(client_handler=handle_schema)

    field_search = add_parser("field-search", help="Search Bloomberg field mnemonics")
    field_search.add_argument("query")
    field_search.add_argument("--timeout-seconds", type=int)
    add_update_option(field_search)
    field_search.set_defaults(client_handler=handle_field_search)

    field_info = add_parser("field-info", help="Fetch Bloomberg field metadata")
    field_info.add_argument("fields")
    field_info.add_argument("--timeout-seconds", type=int)
    add_update_option(field_info)
    field_info.set_defaults(client_handler=handle_field_info)

    instrument_lookup = add_parser("instrument-lookup", help="Search Bloomberg instrument syntax")
    instrument_lookup.add_argument("query")
    instrument_lookup.add_argument("--yellow-key-filter", default="")
    instrument_lookup.add_argument("--max-results", type=int)
    instrument_lookup.add_argument("--timeout-seconds", type=int)
    add_update_option(instrument_lookup)
    instrument_lookup.set_defaults(client_handler=handle_instrument_lookup)

    template = add_parser("template", help="Generate a Bloomberg request payload template")
    template.add_argument("--service", required=True)
    template.add_argument("--request-type", required=True)
    template.add_argument("--include-optional", action="store_true")
    template.add_argument("--timeout-seconds", type=int)
    add_update_option(template)
    template.set_defaults(client_handler=handle_template)

    request_parser = add_parser("request", help="Run a generic Bloomberg request")
    request_parser.add_argument("--service", required=True)
    request_parser.add_argument("--type", dest="request_type", required=True)
    request_parser.add_argument("--payload", required=True, help="JSON string, @file path, or - for stdin.")
    request_parser.add_argument("--timeout-seconds", type=int)
    add_update_option(request_parser)
    request_parser.set_defaults(client_handler=handle_request)

    validate = add_parser("validate", help="Validate a generic Bloomberg request without sending it")
    validate.add_argument("--service", required=True)
    validate.add_argument("--type", dest="request_type", required=True)
    validate.add_argument("--payload", required=True, help="JSON string, @file path, or - for stdin.")
    validate.add_argument("--timeout-seconds", type=int)
    validate.set_defaults(client_handler=handle_validate)

    preflight = add_parser("preflight", help="Estimate cache and budget behavior without sending a request")
    preflight.add_argument("--operation", required=True)
    preflight.add_argument("--payload", default="{}", help="JSON string, @file path, or - for stdin.")
    preflight.add_argument("--estimated-units", type=int)
    preflight.set_defaults(client_handler=handle_preflight)

    usage = add_parser("usage", help="Summarize local bbg-2pc usage ledger")
    usage.add_argument("--limit", type=int, default=200)
    usage.set_defaults(client_handler=handle_usage)

    status = add_parser("status", help="Get market-data hub status")
    status.set_defaults(client_handler=handle_status)

    reset = add_parser("reset", help="Reset the market-data hub connection")
    reset.set_defaults(client_handler=handle_reset)

    watch = add_parser("watch", help="Stream realtime market data as JSON lines")
    watch.add_argument("security")
    watch.add_argument("fields")
    watch.add_argument("--max-events", type=int, default=10)
    watch.add_argument("--timeout-seconds", type=int, default=30)
    watch.add_argument("--option", action="append", default=["interval=1"])
    watch.add_argument(
        "--route",
        choices=("stream", "subscribe"),
        default="subscribe",
        help="Use /api/v1/mktdata/stream or /api/v1/blp/subscribe.",
    )
    watch.set_defaults(client_handler=handle_watch)

    tunnel = add_parser("tunnel", help="Open a foreground SSH tunnel to the Bloomberg workstation")
    tunnel.set_defaults(client_handler=handle_tunnel_foreground, skip_auto_tunnel=True)

    ssh_command = add_parser("ssh-command", help="Print the SSH tunnel command and exit")
    ssh_command.set_defaults(client_handler=handle_ssh_command, skip_auto_tunnel=True)


def run_client_command(args: argparse.Namespace) -> int:
    handler: Callable[[BloombergHttpClient, argparse.Namespace], int] = args.client_handler
    tunnel_config = resolve_tunnel_config(args)
    if getattr(args, "skip_auto_tunnel", False):
        context = nullcontext(False)
    else:
        context = ensure_ssh_tunnel(tunnel_config) if tunnel_config else nullcontext(False)
    with context:
        base_url = args.base_url
        if tunnel_config:
            base_url = tunnel_config.base_url
        client = GuardedBloombergClient(
            BloombergHttpClient(
                base_url=base_url,
                api_token=args.api_token,
                timeout_seconds=args.timeout,
            )
        )
        return handler(client, args)


def resolve_tunnel_config(args: argparse.Namespace, *, ignore_no_tunnel: bool = False) -> SshTunnelConfig | None:
    ssh_target = resolve_ssh_target(args)
    if (args.no_tunnel and not ignore_no_tunnel) or not ssh_target:
        return None

    ssh_options = list(normalize_ssh_options(args.ssh_option))
    if int(args.ssh_port) != 22:
        ssh_options.extend(["-p", str(int(args.ssh_port))])
    if args.identity_file:
        ssh_options.extend(["-i", args.identity_file])

    return SshTunnelConfig(
        target=ssh_target,
        local_host=args.local_host,
        local_port=int(args.local_port),
        remote_host=args.remote_host,
        remote_port=int(args.remote_port),
        ready_timeout_seconds=float(args.tunnel_timeout),
        ssh_executable=args.ssh_executable,
        ssh_options=tuple(ssh_options),
    )


def resolve_ssh_target(args: argparse.Namespace) -> str:
    if args.ssh_target:
        return args.ssh_target
    if not args.ssh_host:
        return ""
    if args.ssh_user:
        return f"{args.ssh_user}@{args.ssh_host}"
    return args.ssh_host


def handle_tunnel_foreground(_client: BloombergHttpClient, args: argparse.Namespace) -> int:
    config = resolve_tunnel_config(args, ignore_no_tunnel=True)
    if config is None:
        raise RuntimeError("Pass --ssh-target/--ssh-host or set BBG_SSH_TARGET/BBG_SSH_HOST.")
    print_json({"status": "starting", "base_url": config.base_url, "ssh_target": config.target})
    with ensure_ssh_tunnel(config):
        print_json({"status": "ready", "base_url": config.base_url})
        try:
            while True:
                import time

                time.sleep(3600)
        except KeyboardInterrupt:
            print_json({"status": "stopping", "base_url": config.base_url})
    return 0


def handle_ssh_command(_client: BloombergHttpClient, args: argparse.Namespace) -> int:
    config = resolve_tunnel_config(args, ignore_no_tunnel=True)
    if config is None:
        raise RuntimeError("Pass --ssh-target/--ssh-host or set BBG_SSH_TARGET/BBG_SSH_HOST.")
    print(" ".join(build_ssh_tunnel_command(config)))
    return 0


def handle_health(client: BloombergHttpClient, _args: argparse.Namespace) -> int:
    payload: dict[str, Any] = {"liveness": client.health()}
    if client.api_token:
        payload["desktop"] = client.bloomberg_health()
    print_json(payload)
    return 0


def handle_bdp(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.bdp(
                [args.security],
                split_csv(args.fields),
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_bdh(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.bdh(
                [args.security],
                split_csv(args.fields),
                start_date=args.start,
                end_date=args.end,
                periodicity=args.periodicity,
                overrides=parse_overrides(args.override),
                adjustment=args.adjustment,
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_price_history(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.price_history(
                [args.security],
                fields=split_csv(args.fields),
                start_date=args.start,
                end_date=args.end,
                periodicity=args.periodicity,
                adjustment=args.adjustment,
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_corporate_action_audit(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    from bbg2pc.corporate_actions import compare_bdh_adjustment_payloads

    securities = [args.security]
    fields = split_csv(args.fields)
    common = {
        "start_date": args.start,
        "end_date": args.end,
        "fields": fields,
        "periodicity": args.periodicity,
        "overrides": parse_overrides(args.override),
        "timeout_seconds": args.timeout_seconds,
        "update": bool(getattr(args, "update", False)),
    }
    raw = client.price_history(securities, adjustment="raw", **common)
    split = client.price_history(securities, adjustment="split", **common)
    split_and_dividend = client.price_history(securities, adjustment="split_and_dividend", **common)
    audit = compare_bdh_adjustment_payloads(
        raw_payload=raw,
        split_payload=split,
        split_and_dividend_payload=split_and_dividend,
        fields=fields,
    )
    audit["request"] = {
        "securities": securities,
        "fields": fields,
        "start_date": args.start,
        "end_date": args.end,
        "periodicity": args.periodicity,
    }
    print_json(audit)
    return 0


def handle_total_return_history(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    field = args.field or _default_total_return_field(args.return_type, args.series)
    overrides = parse_overrides(args.override)
    payload = client.total_return_history(
        [args.security],
        start_date=args.start,
        end_date=args.end,
        field=field,
        periodicity=args.periodicity,
        overrides=overrides,
        timeout_seconds=args.timeout_seconds,
        update=bool(getattr(args, "update", False)),
    )
    response_check = total_return_response_check(payload, field)
    if not response_check["usable"]:
        raise RuntimeError(
            "Bloomberg total-return request produced no usable non-null data. "
            "Check the security, entitlement, date range, and field with field-info."
        )
    if isinstance(payload, dict):
        payload = dict(payload)
        legacy_metadata = {
            "semantic_type": "total_return_history",
            "underlying_operation": "bdh",
            "total_return_field": field,
            "return_type": args.return_type,
            "series": args.series,
            "is_total_return": True,
            "field_validation": {
                "source": "static_total_return_field_candidates" if not args.field else "caller_supplied",
                "status": "verified_candidate",
                "mnemonic": field,
                "field_info_checked": False,
                "response_check": response_check,
            },
            "adjustment": {
                "applied": False,
                "request_policy": "raw",
                "reason": "The selected Bloomberg total-return field controls the return methodology.",
            },
        }
        payload.setdefault("bbg2pc_history_semantics", legacy_metadata)
        payload.setdefault(
            "data_semantics",
            cli_total_return_semantics(
                args,
                field=field,
                overrides=overrides,
                response_check=response_check,
            ),
        )
    print_json(format_cli_payload(payload, args))
    return 0


def cli_total_return_semantics(
    args: argparse.Namespace,
    *,
    field: str,
    overrides: Mapping[str, Any],
    response_check: Mapping[str, Any],
) -> dict[str, Any]:
    metadata = history_semantics_metadata(
        semantic_type="total_return_history",
        securities=[args.security],
        fields=[field],
        source_fields=[field],
        overrides=overrides,
        is_total_return=True,
        return_policy="total_return",
        adjustment_required_for_price_history=False,
    )
    metadata.update(
        {
            "underlying_operation": "bdh",
            "date_range": {"start_date": getattr(args, "start", ""), "end_date": getattr(args, "end", "")},
            "periodicity": getattr(args, "periodicity", "DAILY"),
        }
    )
    metadata["total_return_field"] = field
    metadata["field_validation"] = {
        "source": "static_total_return_field_candidates" if not getattr(args, "field", "") else "caller_supplied",
        "status": "verified_candidate",
        "mnemonic": field,
        "field_info_checked": False,
        "response_check": dict(response_check),
    }
    metadata["adjustment"].update(
        {
            "applied": False,
            "request_policy": "raw",
            "reason": "The selected Bloomberg total-return field controls the return methodology.",
        }
    )
    return metadata


def handle_bds(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.bds(
                [args.security],
                args.field,
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_bars(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.intraday_bars(
            security=args.security,
            start_datetime=args.start,
            end_datetime=args.end,
            event_type=args.event_type,
            interval=args.interval,
            gap_fill_initial_bar=args.gap_fill_initial_bar,
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_ticks(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    flags: dict[str, Any] = {}
    if args.timeout_seconds is not None:
        flags["timeout_seconds"] = int(args.timeout_seconds)
    flags["update"] = bool(getattr(args, "update", False))
    print_json(
        client.intraday_ticks(
            security=args.security,
            event_types=split_csv(args.event_types),
            start_datetime=args.start,
            end_datetime=args.end,
            **flags,
        )
    )
    return 0


def handle_index_members(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.index_members(
                [args.security],
                field=args.field,
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_etf_holdings(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.etf_holdings(
                [args.security],
                field=args.field,
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_chain(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        format_cli_payload(
            client.chain(
                [args.security],
                field=args.field,
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_bond_analytics(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    fields = split_csv(args.fields) if args.fields else None
    print_json(
        format_cli_payload(
            client.bond_analytics(
                [args.security],
                fields=fields,
                overrides=parse_overrides(args.override),
                timeout_seconds=args.timeout_seconds,
                update=bool(getattr(args, "update", False)),
            ),
            args,
        )
    )
    return 0


def handle_services(client: BloombergHttpClient, _args: argparse.Namespace) -> int:
    print_json(client.services(update=bool(getattr(_args, "update", False))))
    return 0


def handle_capabilities(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    services = split_csv(args.services) if args.services else None
    print_json(
        client.capabilities(
            service=args.service or None,
            services=services,
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_schema(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.schema(
            args.service,
            request_type=args.request_type or None,
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_field_search(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.field_search(
            args.query,
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_field_info(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.field_info(
            split_csv(args.fields),
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_instrument_lookup(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.instrument_lookup(
            args.query,
            yellow_key_filter=args.yellow_key_filter or None,
            max_results=args.max_results,
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_template(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.request_template(
            service=args.service,
            request_type=args.request_type,
            include_optional=bool(args.include_optional),
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_request(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.request(
            service=args.service,
            request_type=args.request_type,
            payload=load_json_payload(args.payload),
            timeout_seconds=args.timeout_seconds,
            update=bool(getattr(args, "update", False)),
        )
    )
    return 0


def handle_validate(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.validate_request(
            service=args.service,
            request_type=args.request_type,
            payload=load_json_payload(args.payload),
            timeout_seconds=args.timeout_seconds,
        )
    )
    return 0


def handle_preflight(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(
        client.cache_preflight(
            args.operation,
            load_json_payload(args.payload),
            estimated_units=args.estimated_units,
        )
    )
    return 0


def handle_usage(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    print_json(client.usage_summary(limit=args.limit))
    return 0


def handle_status(client: BloombergHttpClient, _args: argparse.Namespace) -> int:
    print_json(client.mktdata_status())
    return 0


def handle_reset(client: BloombergHttpClient, _args: argparse.Namespace) -> int:
    print_json(client.reset_mktdata_connection())
    return 0


def handle_watch(client: BloombergHttpClient, args: argparse.Namespace) -> int:
    stream: Iterable[dict[str, Any]]
    if args.route == "stream":
        stream = client.stream_mktdata(
            securities=[args.security],
            fields=split_csv(args.fields),
            options=args.option,
            max_events=args.max_events,
            timeout_seconds=args.timeout_seconds,
        )
    else:
        stream = client.subscribe(
            securities=[args.security],
            fields=split_csv(args.fields),
            options=args.option,
            max_events=args.max_events,
            timeout_seconds=args.timeout_seconds,
        )

    for event in stream:
        print_json(event, compact=True)
    return 0


def split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_overrides(items: Iterable[str]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise RuntimeError(f"Override must be FIELD=VALUE, got {item!r}.")
        key, value = item.split("=", 1)
        if not key.strip():
            raise RuntimeError(f"Override field is empty in {item!r}.")
        overrides[key.strip()] = value.strip()
    return overrides


def format_cli_payload(payload: Any, args: argparse.Namespace) -> Any:
    output_format = str(getattr(args, "output_format", "raw") or "raw")
    if output_format.strip().lower() in {"", "raw"}:
        return payload
    if not isinstance(payload, dict):
        return payload
    return apply_output_format(payload, output_format=output_format)


def _default_total_return_field(return_type: str, series: str) -> str:
    key = (str(return_type or "gross").lower(), str(series or "index").lower())
    fields = {
        ("gross", "index"): "TOT_RETURN_INDEX_GROSS_DVDS",
        ("net", "index"): "TOT_RETURN_INDEX_NET_DVDS",
        ("gross", "daily_return"): "DAY_TO_DAY_TOT_RETURN_GROSS_DVDS",
        ("net", "daily_return"): "DAY_TO_DAY_TOT_RETURN_NET_DVDS",
    }
    return fields.get(key, "TOT_RETURN_INDEX_GROSS_DVDS")


def _payload_has_non_null_field(payload: Any, field: str) -> bool:
    if not isinstance(payload, Mapping):
        return False
    results = payload.get("results")
    if isinstance(results, list):
        for result in results:
            if isinstance(result, Mapping) and _rows_have_non_null_field(result.get("rows"), field):
                return True
    messages = payload.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, Mapping):
                continue
            message_payload = message.get("payload")
            if not isinstance(message_payload, Mapping):
                continue
            security_data = message_payload.get("securityData")
            items = security_data if isinstance(security_data, list) else [security_data]
            for item in items:
                if isinstance(item, Mapping) and _rows_have_non_null_field(item.get("fieldData") or item.get("field_data"), field):
                    return True
    return False


def _rows_have_non_null_field(rows: Any, field: str) -> bool:
    if not isinstance(rows, list):
        return False
    return any(isinstance(row, Mapping) and row.get(field) not in (None, "") for row in rows)


def load_json_payload(value: str) -> Mapping[str, Any]:
    if value == "-":
        text = sys.stdin.read()
    elif value.startswith("@"):
        with open(value[1:], "r", encoding="utf-8") as handle:
            text = handle.read()
    else:
        text = value

    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise RuntimeError("Generic request payload must be a JSON object.")
    return payload


def print_json(payload: Any, *, compact: bool = False) -> None:
    if compact:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str), flush=True)
        return
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
