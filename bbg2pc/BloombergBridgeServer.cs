using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Bloomberglp.Blpapi;

namespace Bbg2Pc
{
    internal static class Program
    {
        private static int Main(string[] args)
        {
            try
            {
                var settings = ServerSettings.FromArgs(args);
                NativeLoader.PrepareBloombergNativePath();

                using (var api = new BloombergDesktopApiClient())
                using (var marketDataHub = new MarketDataHub())
                using (var server = new BloombergBridgeServer(settings, api, marketDataHub))
                {
                    server.Start();
                    return 0;
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("Fatal server error: " + ex);
                return 1;
            }
        }
    }

    internal sealed class ServerSettings
    {
        public string ListenHost { get; private set; }
        public int Port { get; private set; }
        public string ApiToken { get; private set; }
        public int RequestTimeoutSeconds { get; private set; }
        public int MaxBodyBytes { get; private set; }
        public bool AllowRemoteBind { get; private set; }

        public static ServerSettings FromArgs(string[] args)
        {
            var values = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (var i = 0; i < args.Length; i++)
            {
                var arg = args[i];
                if (!arg.StartsWith("--", StringComparison.Ordinal))
                {
                    continue;
                }

                var key = arg.Substring(2);
                if (IsSwitchArgument(key))
                {
                    if (i + 1 < args.Length && !args[i + 1].StartsWith("--", StringComparison.Ordinal) && IsBooleanLiteral(args[i + 1]))
                    {
                        values[key] = args[i + 1];
                        i++;
                    }
                    else
                    {
                        values[key] = "true";
                    }
                    continue;
                }

                if (i + 1 >= args.Length)
                {
                    throw new ArgumentException("Missing value for argument " + arg);
                }

                values[key] = args[i + 1];
                i++;
            }

            var listenHost = ReadFirst(values, "host", Environment.GetEnvironmentVariable("BBG_API_LISTEN_HOST"), "127.0.0.1");
            var portText = ReadFirst(values, "port", Environment.GetEnvironmentVariable("BBG_API_PORT"), "8787");
            var apiToken = ReadFirst(values, "api-token", Environment.GetEnvironmentVariable("BBG_API_TOKEN"), string.Empty);
            var requestTimeoutText = ReadFirst(values, "request-timeout-seconds", Environment.GetEnvironmentVariable("BBG_API_REQUEST_TIMEOUT_SECONDS"), "300");
            var maxBodyBytesText = ReadFirst(values, "max-body-bytes", Environment.GetEnvironmentVariable("BBG_API_MAX_BODY_BYTES"), "16777216");
            var allowRemoteBindText = ReadFirst(values, "allow-remote-bind", Environment.GetEnvironmentVariable("BBG_API_ALLOW_REMOTE_BIND"), "false");

            int port;
            if (!int.TryParse(portText, NumberStyles.Integer, CultureInfo.InvariantCulture, out port) || port < 1 || port > 65535)
            {
                throw new ArgumentException("Port must be an integer between 1 and 65535.");
            }

            if (string.IsNullOrWhiteSpace(apiToken))
            {
                throw new ArgumentException("API token is required. Pass --api-token or set BBG_API_TOKEN.");
            }

            int requestTimeoutSeconds;
            if (!int.TryParse(requestTimeoutText, NumberStyles.Integer, CultureInfo.InvariantCulture, out requestTimeoutSeconds) || requestTimeoutSeconds < 1)
            {
                throw new ArgumentException("request-timeout-seconds must be a positive integer.");
            }

            int maxBodyBytes;
            if (!int.TryParse(maxBodyBytesText, NumberStyles.Integer, CultureInfo.InvariantCulture, out maxBodyBytes) || maxBodyBytes < 1024)
            {
                throw new ArgumentException("max-body-bytes must be an integer of at least 1024.");
            }

            var allowRemoteBind = ParseBoolean(allowRemoteBindText, "allow-remote-bind");
            if (!allowRemoteBind && !IsLoopbackListenHost(listenHost))
            {
                throw new ArgumentException(
                    "Refusing to bind Bloomberg bridge to non-loopback listen host '" + listenHost +
                    "'. Use --allow-remote-bind or set BBG_API_ALLOW_REMOTE_BIND=1 only behind an authenticated gateway on a private network.");
            }

            return new ServerSettings
            {
                ListenHost = listenHost,
                Port = port,
                ApiToken = apiToken,
                RequestTimeoutSeconds = requestTimeoutSeconds,
                MaxBodyBytes = maxBodyBytes,
                AllowRemoteBind = allowRemoteBind
            };
        }

        private static bool IsSwitchArgument(string key)
        {
            return key.Equals("allow-remote-bind", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsBooleanLiteral(string value)
        {
            if (string.IsNullOrWhiteSpace(value))
            {
                return false;
            }

            var normalized = value.Trim();
            return normalized.Equals("1", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("0", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("true", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("false", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("yes", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("no", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("on", StringComparison.OrdinalIgnoreCase) ||
                   normalized.Equals("off", StringComparison.OrdinalIgnoreCase);
        }

        private static bool ParseBoolean(string value, string name)
        {
            if (string.IsNullOrWhiteSpace(value))
            {
                return false;
            }

            var normalized = value.Trim();
            if (normalized.Equals("1", StringComparison.OrdinalIgnoreCase) ||
                normalized.Equals("true", StringComparison.OrdinalIgnoreCase) ||
                normalized.Equals("yes", StringComparison.OrdinalIgnoreCase) ||
                normalized.Equals("on", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }

            if (normalized.Equals("0", StringComparison.OrdinalIgnoreCase) ||
                normalized.Equals("false", StringComparison.OrdinalIgnoreCase) ||
                normalized.Equals("no", StringComparison.OrdinalIgnoreCase) ||
                normalized.Equals("off", StringComparison.OrdinalIgnoreCase))
            {
                return false;
            }

            throw new ArgumentException(name + " must be a boolean value: 1/0, true/false, yes/no, or on/off.");
        }

        private static bool IsLoopbackListenHost(string host)
        {
            var address = BloombergBridgeServer.ParseListenAddress(host);
            return IPAddress.IsLoopback(address);
        }

        private static string ReadFirst(IDictionary<string, string> values, string key, string envValue, string fallback)
        {
            string value;
            if (values.TryGetValue(key, out value) && !string.IsNullOrWhiteSpace(value))
            {
                return value;
            }

            if (!string.IsNullOrWhiteSpace(envValue))
            {
                return envValue;
            }

            return fallback;
        }
    }

    internal sealed class BloombergBridgeServer : IDisposable
    {
        private readonly ServerSettings _settings;
        private readonly BloombergDesktopApiClient _api;
        private readonly MarketDataHub _marketDataHub;
        private readonly TcpListener _listener;
        private bool _disposed;
        private volatile bool _running;

        public BloombergBridgeServer(ServerSettings settings, BloombergDesktopApiClient api, MarketDataHub marketDataHub)
        {
            _settings = settings;
            _api = api;
            _marketDataHub = marketDataHub;
            _listener = new TcpListener(ParseListenAddress(settings.ListenHost), settings.Port);
        }

        public void Start()
        {
            _listener.Start();
            _running = true;
            Console.WriteLine("Bloomberg bridge listening on " + BuildAddress(_settings.ListenHost, _settings.Port));
            Console.WriteLine("Use SSH local port forwarding instead of exposing this port publicly.");
            Console.WriteLine("Press Ctrl+C to stop.");

            Console.CancelKeyPress += OnCancelKeyPress;

            while (_running)
            {
                try
                {
                    var client = _listener.AcceptTcpClient();
                    ThreadPool.QueueUserWorkItem(_ => HandleClient(client));
                }
                catch (SocketException)
                {
                    if (_running)
                    {
                        throw;
                    }
                }
                catch (ObjectDisposedException)
                {
                    break;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine("Listener error: " + ex.Message);
                }
            }
        }

        private void HandleClient(TcpClient client)
        {
            using (client)
            {
                try
                {
                    var request = SimpleHttp.ReadRequest(client.GetStream(), _settings.MaxBodyBytes);
                    var path = NormalizePath(request.Path);
                    if (string.IsNullOrEmpty(path))
                    {
                        path = "/";
                    }

                    if (request.Method == "GET" && path.Equals("/healthz", StringComparison.OrdinalIgnoreCase))
                    {
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "service", "bbg-2pc-dotnet" },
                            { "checkedAtUtc", DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) }
                        });
                        return;
                    }

                    if (path.StartsWith("/api/v1/", StringComparison.OrdinalIgnoreCase) && !IsAuthorized(request))
                    {
                        SimpleHttp.WriteJson(client.GetStream(), 401, BuildErrorEnvelope(
                            401,
                            "Unauthorized",
                            "UNAUTHORIZED",
                            "dotnet_bridge",
                            false));
                        return;
                    }

                    if (request.Method == "GET" && path.Equals("/api/v1/health", StringComparison.OrdinalIgnoreCase))
                    {
                        SimpleHttp.WriteJson(client.GetStream(), 200, _api.GetHealth());
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/bdp", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.ReferenceData(
                            JsonUtil.ReadStringList(body, "securities"),
                            JsonUtil.ReadStringList(body, "fields"),
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "bdp" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/bds", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var field = JsonUtil.ReadRequiredString(body, "field");
                        var result = _api.ReferenceData(
                            JsonUtil.ReadStringList(body, "securities"),
                            new List<string> { field },
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "bds" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/index-members", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var field = JsonUtil.ReadOptionalString(body, "field", "INDX_MEMBERS");
                        var result = _api.ReferenceData(
                            JsonUtil.ReadStringList(body, "securities"),
                            new List<string> { field },
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "index-members" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/etf-holdings", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var field = JsonUtil.ReadOptionalString(body, "field", "ETF_UNDL_HOLDINGS");
                        var result = _api.ReferenceData(
                            JsonUtil.ReadStringList(body, "securities"),
                            new List<string> { field },
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "etf-holdings" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/chain", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var field = JsonUtil.ReadOptionalString(body, "field", "CHAIN_TICKERS");
                        var result = _api.ReferenceData(
                            JsonUtil.ReadStringList(body, "securities"),
                            new List<string> { field },
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "chain" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/bond-analytics", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var fields = JsonUtil.ReadStringList(body, "fields");
                        if (fields.Count == 0)
                        {
                            fields = new List<string>
                            {
                                "PX_LAST",
                                "YLD_YTM_MID",
                                "DUR_ADJ_MID",
                                "CONVEXITY",
                                "OAS_SPREAD_MID",
                                "Z_SPRD_MID",
                                "ASW_SPREAD_MID",
                                "CRNCY"
                            };
                        }
                        var result = _api.ReferenceData(
                            JsonUtil.ReadStringList(body, "securities"),
                            fields,
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "bond-analytics" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/bdh", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.HistoricalData(
                            JsonUtil.ReadStringList(body, "securities"),
                            JsonUtil.ReadStringList(body, "fields"),
                            JsonUtil.ReadRequiredString(body, "start_date"),
                            JsonUtil.ReadRequiredString(body, "end_date"),
                            JsonUtil.ReadOptionalString(body, "periodicity", "DAILY"),
                            JsonUtil.ReadStringDictionary(body, "overrides"),
                            JsonUtil.ReadOptionalString(body, "adjustment", JsonUtil.ReadOptionalString(body, "adjustment_policy", null)),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "bdh" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/intraday-bars", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.IntradayBars(
                            JsonUtil.ReadRequiredString(body, "security"),
                            JsonUtil.ReadOptionalString(body, "event_type", "TRADE"),
                            JsonUtil.ReadOptionalInt(body, "interval", 15),
                            JsonUtil.ReadRequiredString(body, "start_datetime"),
                            JsonUtil.ReadRequiredString(body, "end_datetime"),
                            JsonUtil.ReadOptionalBool(body, "gap_fill_initial_bar", false),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "intraday-bars" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/intraday-ticks", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.IntradayTicks(
                            JsonUtil.ReadRequiredString(body, "security"),
                            JsonUtil.ReadStringList(body, "event_types"),
                            JsonUtil.ReadRequiredString(body, "start_datetime"),
                            JsonUtil.ReadRequiredString(body, "end_datetime"),
                            JsonUtil.ReadOptionalBool(body, "include_condition_codes", false),
                            JsonUtil.ReadOptionalBool(body, "include_non_plottable_events", false),
                            JsonUtil.ReadOptionalBool(body, "include_exchange_codes", false),
                            JsonUtil.ReadOptionalBool(body, "include_broker_codes", false),
                            JsonUtil.ReadOptionalBool(body, "include_rps_codes", false),
                            JsonUtil.ReadOptionalBool(body, "include_bic_mic_codes", false),
                            JsonUtil.ReadOptionalBool(body, "include_trade_time", false),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "intraday-ticks" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" &&
                        (path.Equals("/api/v1/request", StringComparison.OrdinalIgnoreCase) ||
                         path.Equals("/api/v1/blp/request", StringComparison.OrdinalIgnoreCase)))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.ExecuteRawRequest(
                            JsonUtil.ReadRequiredString(body, "service"),
                            JsonUtil.ReadRequiredString(body, "request_type"),
                            JsonUtil.ReadObjectDictionary(body, "payload"),
                            ReadRequestTimeout(body));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "request" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/blp/validate", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.ValidateRawRequest(
                            JsonUtil.ReadRequiredString(body, "service"),
                            JsonUtil.ReadRequiredString(body, "request_type"),
                            JsonUtil.ReadObjectDictionary(body, "payload"));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "blp-validate" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "GET" && path.Equals("/api/v1/blp/capabilities", StringComparison.OrdinalIgnoreCase))
                    {
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "blp-capabilities" },
                            { "data", _api.GetCapabilities(null) }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/blp/capabilities", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.GetCapabilities(
                            JsonUtil.ReadOptionalString(body, "service", null),
                            JsonUtil.ReadStringList(body, "services"));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "blp-capabilities" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/blp/template", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.BuildRequestTemplate(
                            JsonUtil.ReadRequiredString(body, "service"),
                            JsonUtil.ReadRequiredString(body, "request_type"),
                            JsonUtil.ReadOptionalBool(body, "include_optional", false));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "blp-template" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "GET" && path.Equals("/api/v1/blp/services", StringComparison.OrdinalIgnoreCase))
                    {
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "blp-services" },
                            { "data", _api.GetServiceHints() }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/blp/schema", StringComparison.OrdinalIgnoreCase))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var result = _api.DescribeService(
                            JsonUtil.ReadRequiredString(body, "service"),
                            JsonUtil.ReadOptionalString(body, "request_type", null));
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "blp-schema" },
                            { "data", result }
                        });
                        return;
                    }

                    if (request.Method == "GET" && path.Equals("/api/v1/mktdata/status", StringComparison.OrdinalIgnoreCase))
                    {
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "mktdata-status" },
                            { "data", _marketDataHub.GetStatusSnapshot() }
                        });
                        return;
                    }

                    if (request.Method == "POST" && path.Equals("/api/v1/mktdata/reset", StringComparison.OrdinalIgnoreCase))
                    {
                        _marketDataHub.ResetConnection("manual_reset");
                        SimpleHttp.WriteJson(client.GetStream(), 200, new Dictionary<string, object>
                        {
                            { "ok", true },
                            { "endpoint", "mktdata-reset" },
                            { "data", _marketDataHub.GetStatusSnapshot() }
                        });
                        return;
                    }

                    if (request.Method == "POST" &&
                        (path.Equals("/api/v1/mktdata/stream", StringComparison.OrdinalIgnoreCase) ||
                         path.Equals("/api/v1/blp/subscribe", StringComparison.OrdinalIgnoreCase)))
                    {
                        var body = ReadBodyAsDictionary(request);
                        var serviceName = JsonUtil.ReadOptionalString(body, "service", "//blp/mktdata");
                        if (!serviceName.Equals("//blp/mktdata", StringComparison.OrdinalIgnoreCase))
                        {
                            throw new ArgumentException("Only //blp/mktdata subscriptions are currently supported by the streaming hub. Use /api/v1/blp/request for request/response services.");
                        }
                        _marketDataHub.StreamToClient(
                            client.GetStream(),
                            JsonUtil.ReadStringList(body, "securities"),
                            JsonUtil.ReadStringList(body, "fields"),
                            JsonUtil.ReadStringList(body, "options"),
                            JsonUtil.ReadOptionalInt(body, "max_events", 20),
                            JsonUtil.ReadOptionalInt(body, "timeout_seconds", 30));
                        return;
                    }

                    SimpleHttp.WriteJson(client.GetStream(), 404, BuildErrorEnvelope(
                        404,
                        "Not found",
                        "NOT_FOUND",
                        "dotnet_bridge",
                        false));
                }
                catch (ArgumentException ex)
                {
                    TryWriteJson(client.GetStream(), 400, BuildErrorEnvelope(
                        400,
                        ex.Message,
                        "BAD_REQUEST",
                        "dotnet_bridge",
                        false));
                }
                catch (SimpleHttpException ex)
                {
                    TryWriteJson(client.GetStream(), ex.StatusCode, BuildErrorEnvelope(
                        ex.StatusCode,
                        ex.Message,
                        ErrorCodeForStatus(ex.StatusCode),
                        "dotnet_bridge",
                        RetryableForStatus(ex.StatusCode)));
                }
                catch (InvalidOperationException ex)
                {
                    Console.Error.WriteLine("Bloomberg availability error: " + ex);
                    TryWriteJson(client.GetStream(), 503, BuildErrorEnvelope(
                        503,
                        "Bloomberg Desktop API is unavailable.",
                        "BLOOMBERG_UNAVAILABLE",
                        "dotnet_bridge",
                        true));
                }
                catch (TimeoutException ex)
                {
                    Console.Error.WriteLine("Bloomberg timeout error: " + ex);
                    TryWriteJson(client.GetStream(), 504, BuildErrorEnvelope(
                        504,
                        "Bloomberg request timed out.",
                        "BLOOMBERG_TIMEOUT",
                        "dotnet_bridge",
                        true));
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine("Unhandled request error: " + ex);
                    TryWriteJson(client.GetStream(), 500, BuildErrorEnvelope(
                        500,
                        "Internal server error.",
                        "INTERNAL_ERROR",
                        "dotnet_bridge",
                        false));
                }
            }
        }

        internal static Dictionary<string, object> BuildErrorEnvelope(
            int statusCode,
            string message,
            string code,
            string origin,
            bool retryable,
            object details = null)
        {
            return new Dictionary<string, object>
            {
                { "ok", false },
                { "schema_version", "bbg2pc.response.v1" },
                { "data", null },
                { "issues", new object[0] },
                { "error", message },
                {
                    "error_info",
                    new Dictionary<string, object>
                    {
                        { "message", message },
                        { "code", code },
                        { "origin", origin },
                        { "retryable", retryable },
                        { "http_status", statusCode },
                        { "details", details }
                    }
                }
            };
        }

        private static string ErrorCodeForStatus(int statusCode)
        {
            switch (statusCode)
            {
                case 400:
                    return "BAD_REQUEST";
                case 401:
                    return "UNAUTHORIZED";
                case 404:
                    return "NOT_FOUND";
                case 405:
                    return "METHOD_NOT_ALLOWED";
                case 413:
                    return "PAYLOAD_TOO_LARGE";
                case 431:
                    return "REQUEST_HEADERS_TOO_LARGE";
                case 500:
                    return "INTERNAL_ERROR";
                case 501:
                    return "NOT_IMPLEMENTED";
                case 503:
                    return "BLOOMBERG_UNAVAILABLE";
                case 504:
                    return "BLOOMBERG_TIMEOUT";
                default:
                    return "HTTP_ERROR";
            }
        }

        private static bool RetryableForStatus(int statusCode)
        {
            return statusCode == 408 ||
                   statusCode == 429 ||
                   statusCode == 500 ||
                   statusCode == 502 ||
                   statusCode == 503 ||
                   statusCode == 504;
        }

        private static void TryWriteJson(NetworkStream stream, int statusCode, object payload)
        {
            try
            {
                SimpleHttp.WriteJson(stream, statusCode, payload);
            }
            catch (IOException)
            {
                // The client already disconnected; keep the bridge process alive.
            }
            catch (ObjectDisposedException)
            {
                // The client already disconnected; keep the bridge process alive.
            }
            catch (SocketException)
            {
                // The client already disconnected; keep the bridge process alive.
            }
        }

        private Dictionary<string, object> ReadBodyAsDictionary(SimpleHttpRequest request)
        {
            if (string.IsNullOrWhiteSpace(request.BodyText))
            {
                return new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
            }

            var serializer = JsonUtil.CreateSerializer();
            var data = serializer.DeserializeObject(request.BodyText) as Dictionary<string, object>;
            if (data == null)
            {
                throw new ArgumentException("Request body must be a JSON object.");
            }

            return new Dictionary<string, object>(data, StringComparer.OrdinalIgnoreCase);
        }

        private bool IsAuthorized(SimpleHttpRequest request)
        {
            var header = request.GetHeader("Authorization");
            if (string.IsNullOrWhiteSpace(header) || !header.TrimStart().StartsWith("Bearer ", StringComparison.Ordinal))
            {
                return false;
            }

            var actual = header.Trim().Substring("Bearer ".Length).Trim();
            return FixedTimeEquals(actual, _settings.ApiToken);
        }

        private int ReadRequestTimeout(IDictionary<string, object> body)
        {
            var timeoutSeconds = JsonUtil.ReadOptionalInt(body, "timeout_seconds", _settings.RequestTimeoutSeconds);
            if (timeoutSeconds <= 0)
            {
                throw new ArgumentException("timeout_seconds must be greater than 0.");
            }

            return timeoutSeconds;
        }

        private static string NormalizePath(string rawPath)
        {
            var path = rawPath ?? "/";
            var queryIndex = path.IndexOf('?');
            if (queryIndex >= 0)
            {
                path = path.Substring(0, queryIndex);
            }

            path = path.TrimEnd('/');
            return string.IsNullOrEmpty(path) ? "/" : path;
        }

        private static bool FixedTimeEquals(string actual, string expected)
        {
            var actualBytes = Encoding.UTF8.GetBytes(actual ?? string.Empty);
            var expectedBytes = Encoding.UTF8.GetBytes(expected ?? string.Empty);
            var diff = actualBytes.Length ^ expectedBytes.Length;
            var maxLength = Math.Max(actualBytes.Length, expectedBytes.Length);

            for (var i = 0; i < maxLength; i++)
            {
                var actualByte = i < actualBytes.Length ? actualBytes[i] : (byte)0;
                var expectedByte = i < expectedBytes.Length ? expectedBytes[i] : (byte)0;
                diff |= actualByte ^ expectedByte;
            }

            return diff == 0;
        }

        private static string BuildAddress(string host, int port)
        {
            return string.Format(CultureInfo.InvariantCulture, "http://{0}:{1}/", host, port);
        }

        internal static IPAddress ParseListenAddress(string host)
        {
            if (string.IsNullOrWhiteSpace(host) || host == "0.0.0.0" || host == "*")
            {
                return IPAddress.Any;
            }

            if (host.Equals("localhost", StringComparison.OrdinalIgnoreCase))
            {
                return IPAddress.Loopback;
            }

            IPAddress ipAddress;
            if (IPAddress.TryParse(host, out ipAddress))
            {
                return ipAddress;
            }

            throw new ArgumentException("Listen host must be localhost, 0.0.0.0, or a numeric IP address.");
        }

        private void OnCancelKeyPress(object sender, ConsoleCancelEventArgs e)
        {
            e.Cancel = true;
            Dispose();
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }

            _disposed = true;
            _running = false;
            try
            {
                _listener.Stop();
            }
            catch
            {
                // Best-effort cleanup only.
            }

            _listener.Server.Close();
        }
    }

    internal sealed class SimpleHttpRequest
    {
        public string Method { get; set; }
        public string Path { get; set; }
        public Dictionary<string, string> Headers { get; private set; }
        public string BodyText { get; set; }

        public SimpleHttpRequest()
        {
            Headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        }

        public string GetHeader(string name)
        {
            string value;
            return Headers.TryGetValue(name, out value) ? value : null;
        }
    }

    internal static class SimpleHttp
    {
        public static SimpleHttpRequest ReadRequest(NetworkStream stream, int maxBodyBytes)
        {
            var headerBytes = ReadHeaders(stream);
            var headerText = Encoding.ASCII.GetString(headerBytes);
            var headerLines = headerText.Split(new[] { "\r\n" }, StringSplitOptions.None);
            if (headerLines.Length == 0)
            {
                throw new ArgumentException("Invalid HTTP request.");
            }

            var requestLine = headerLines[0].Split(' ');
            if (requestLine.Length < 2)
            {
                throw new ArgumentException("Invalid HTTP request line.");
            }

            var request = new SimpleHttpRequest
            {
                Method = requestLine[0].Trim().ToUpperInvariant(),
                Path = requestLine[1].Trim()
            };

            for (var i = 1; i < headerLines.Length; i++)
            {
                var line = headerLines[i];
                if (string.IsNullOrEmpty(line))
                {
                    continue;
                }

                var separator = line.IndexOf(':');
                if (separator <= 0)
                {
                    continue;
                }

                var name = line.Substring(0, separator).Trim();
                var value = line.Substring(separator + 1).Trim();
                request.Headers[name] = value;
            }

            var contentLength = 0;
            var contentLengthHeader = request.GetHeader("Content-Length");
            if (!string.IsNullOrWhiteSpace(contentLengthHeader))
            {
                if (!int.TryParse(contentLengthHeader, NumberStyles.Integer, CultureInfo.InvariantCulture, out contentLength) || contentLength < 0)
                {
                    throw new SimpleHttpException(400, "Invalid Content-Length header.");
                }
            }

            if (contentLength > maxBodyBytes)
            {
                throw new SimpleHttpException(413, "Request body is too large.");
            }

            if (contentLength > 0)
            {
                var bodyBytes = ReadBody(stream, contentLength);
                request.BodyText = Encoding.UTF8.GetString(bodyBytes);
            }
            else
            {
                request.BodyText = string.Empty;
            }

            return request;
        }

        public static void WriteJson(NetworkStream stream, int statusCode, object payload)
        {
            var serializer = JsonUtil.CreateSerializer();
            var body = Encoding.UTF8.GetBytes(serializer.Serialize(payload));
            var statusText = StatusText(statusCode);
            var headers = string.Format(
                CultureInfo.InvariantCulture,
                "HTTP/1.1 {0} {1}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {2}\r\nConnection: close\r\n\r\n",
                statusCode,
                statusText,
                body.Length);
            var headerBytes = Encoding.ASCII.GetBytes(headers);
            stream.Write(headerBytes, 0, headerBytes.Length);
            stream.Write(body, 0, body.Length);
            stream.Flush();
        }

        public static void WriteSsePrelude(NetworkStream stream)
        {
            var headers =
                "HTTP/1.1 200 OK\r\n" +
                "Content-Type: text/event-stream; charset=utf-8\r\n" +
                "Cache-Control: no-cache\r\n" +
                "Connection: close\r\n" +
                "X-Accel-Buffering: no\r\n\r\n";
            var headerBytes = Encoding.ASCII.GetBytes(headers);
            stream.Write(headerBytes, 0, headerBytes.Length);
            stream.Flush();
        }

        public static void WriteSseEvent(NetworkStream stream, string eventName, object payload)
        {
            var serializer = JsonUtil.CreateSerializer();
            var json = serializer.Serialize(payload);
            var builder = new StringBuilder();
            if (!string.IsNullOrWhiteSpace(eventName))
            {
                builder.Append("event: ").Append(eventName).Append("\r\n");
            }

            using (var reader = new StringReader(json))
            {
                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    builder.Append("data: ").Append(line).Append("\r\n");
                }
            }

            builder.Append("\r\n");
            var bytes = Encoding.UTF8.GetBytes(builder.ToString());
            stream.Write(bytes, 0, bytes.Length);
            stream.Flush();
        }

        public static void WriteSseComment(NetworkStream stream, string comment)
        {
            var text = string.Format(CultureInfo.InvariantCulture, ": {0}\r\n\r\n", comment ?? string.Empty);
            var bytes = Encoding.UTF8.GetBytes(text);
            stream.Write(bytes, 0, bytes.Length);
            stream.Flush();
        }

        private static byte[] ReadHeaders(NetworkStream stream)
        {
            var buffer = new List<byte>(1024);
            while (true)
            {
                var value = stream.ReadByte();
                if (value < 0)
                {
                    throw new IOException("Unexpected end of stream while reading HTTP headers.");
                }

                buffer.Add((byte)value);
                var count = buffer.Count;
                if (count >= 4 &&
                    buffer[count - 4] == '\r' &&
                    buffer[count - 3] == '\n' &&
                    buffer[count - 2] == '\r' &&
                    buffer[count - 1] == '\n')
                {
                    break;
                }

                if (count > 64 * 1024)
                {
                    throw new SimpleHttpException(431, "HTTP headers are too large.");
                }
            }

            return buffer.ToArray();
        }

        private static byte[] ReadBody(NetworkStream stream, int contentLength)
        {
            var buffer = new byte[contentLength];
            var offset = 0;
            while (offset < contentLength)
            {
                var read = stream.Read(buffer, offset, contentLength - offset);
                if (read <= 0)
                {
                    throw new IOException("Unexpected end of stream while reading HTTP body.");
                }

                offset += read;
            }

            return buffer;
        }

        private static string StatusText(int statusCode)
        {
            switch (statusCode)
            {
                case 200:
                    return "OK";
                case 400:
                    return "Bad Request";
                case 401:
                    return "Unauthorized";
                case 404:
                    return "Not Found";
                case 413:
                    return "Payload Too Large";
                case 431:
                    return "Request Header Fields Too Large";
                case 500:
                    return "Internal Server Error";
                case 503:
                    return "Service Unavailable";
                case 504:
                    return "Gateway Timeout";
                default:
                    return "OK";
            }
        }
    }

    internal sealed class SimpleHttpException : Exception
    {
        public int StatusCode { get; private set; }

        public SimpleHttpException(int statusCode, string message)
            : base(message)
        {
            StatusCode = statusCode;
        }
    }

    internal sealed class BloombergDesktopApiClient : IDisposable
    {
        private static readonly string[] KnownServiceNames = new[]
        {
            "//blp/refdata",
            "//blp/apiflds",
            "//blp/instruments",
            "//blp/mktdata",
            "//blp/mktbar",
            "//blp/news",
            "//blp/mktnews"
        };

        private readonly object _sync = new object();
        private Session _session;
        private readonly Dictionary<string, Service> _services = new Dictionary<string, Service>(StringComparer.OrdinalIgnoreCase);
        private string _lastError;
        private DateTime _lastConnectAttemptUtc = DateTime.MinValue;

        public IDictionary<string, object> GetHealth()
        {
            bool connected;
            string lastError;

            lock (_sync)
            {
                connected = EnsureServiceLocked("//blp/refdata");
                lastError = _lastError;
            }

            return new Dictionary<string, object>
            {
                { "ok", connected },
                { "service", "bbg-2pc-dotnet" },
                { "desktopApiConnected", connected },
                { "host", "127.0.0.1" },
                { "port", 8194 },
                { "checkedAtUtc", DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) },
                { "message", connected ? "Desktop API session is ready." : "Desktop API session is not ready. Keep Bloomberg Terminal open and logged in on this machine." },
                { "lastError", lastError }
            };
        }

        public IDictionary<string, object> GetServiceHints()
        {
            return new Dictionary<string, object>
            {
                { "knownServices", new List<string>(KnownServiceNames) },
                { "note", "This is a hint list, not a permission list. The bridge will attempt to open any service name supplied to /api/v1/blp/request or /api/v1/blp/schema on the local Desktop API session." }
            };
        }

        public object GetCapabilities(string serviceName)
        {
            return GetCapabilities(serviceName, null);
        }

        public object GetCapabilities(string serviceName, IList<string> serviceNames)
        {
            var requested = CapabilityServiceList(serviceName, serviceNames);
            var services = new List<object>();
            lock (_sync)
            {
                foreach (var rawServiceName in requested)
                {
                    var name = string.IsNullOrWhiteSpace(rawServiceName) ? "" : rawServiceName.Trim();
                    if (string.IsNullOrWhiteSpace(name))
                    {
                        continue;
                    }
                    services.Add(BuildServiceCapabilityLocked(name));
                }
            }

            return new Dictionary<string, object>
            {
                { "status", "success" },
                { "operation", "capabilities" },
                { "schema_version", "bbg2pc.capabilities.v1" },
                { "runtime", new Dictionary<string, object>
                    {
                        { "bridge_runtime", "dotnet_bridge" },
                        { "supports_request", true },
                        { "supports_validate", true },
                        { "supports_schema", true },
                        { "supports_template", true },
                        { "supports_subscription", true }
                    }
                },
                { "services", services },
                { "service_count", services.Count },
                { "issues", new List<object>() },
                { "runtime_name", ".NET Bloomberg Desktop API" },
                { "source", "Bloomberg Desktop API service introspection" }
            };
        }

        private static List<string> CapabilityServiceList(string serviceName, IList<string> serviceNames)
        {
            var requested = new List<string>();
            if (!string.IsNullOrWhiteSpace(serviceName))
            {
                requested.Add(serviceName);
            }
            if (serviceNames != null)
            {
                requested.AddRange(serviceNames);
            }
            if (requested.Count == 0)
            {
                requested.AddRange(KnownServiceNames);
            }

            var cleaned = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var item in requested)
            {
                var name = string.IsNullOrWhiteSpace(item) ? "" : item.Trim();
                if (string.IsNullOrWhiteSpace(name) || seen.Contains(name))
                {
                    continue;
                }
                seen.Add(name);
                cleaned.Add(name);
            }
            if (cleaned.Count > 25)
            {
                throw new ArgumentException("services may contain at most 25 service names.");
            }
            return cleaned;
        }

        private object BuildServiceCapabilityLocked(string serviceName)
        {
            var cacheHit = _services.ContainsKey(serviceName);
            var opened = EnsureServiceLocked(serviceName);
            var operations = new List<object>();
            var eventDefinitions = new List<object>();
            var message = opened ? "" : (_lastError ?? "Unable to open Bloomberg service: " + serviceName);
            if (opened)
            {
                var service = _services[serviceName];
                foreach (Operation operation in service.Operations)
                {
                    operations.Add(SummarizeOperation(operation));
                }
                foreach (SchemaElementDefinition eventDefinition in service.EventDefinitions)
                {
                    eventDefinitions.Add(SummarizeEventDefinition(eventDefinition));
                }
            }

            var payload = new Dictionary<string, object>
            {
                { "service", serviceName },
                { "open", opened },
                { "openable", opened },
                { "open_status", opened ? "open" : "not_open" },
                { "runtime_cache", new Dictionary<string, object>
                    {
                        { "hit", cacheHit },
                        { "age_seconds", null }
                    }
                },
                { "operationCount", operations.Count },
                { "eventDefinitionCount", eventDefinitions.Count },
                { "operations", operations },
                { "eventDefinitions", eventDefinitions },
                { "event_definitions", eventDefinitions },
                { "issues", new List<object>() },
                { "schemaDigest", StableDigest(new Dictionary<string, object>
                    {
                        { "operations", operations },
                        { "eventDefinitions", eventDefinitions }
                    })
                }
            };
            payload["schema_digest"] = "sha256:" + payload["schemaDigest"];
            if (!string.IsNullOrWhiteSpace(message))
            {
                payload["message"] = message;
                ((List<object>)payload["issues"]).Add(new Dictionary<string, object>
                {
                    { "code", "SERVICE_OPEN_FAILED" },
                    { "message", message }
                });
            }
            return payload;
        }

        public object DescribeService(string serviceName, string requestType)
        {
            lock (_sync)
            {
                if (!EnsureServiceLocked(serviceName))
                {
                    throw new InvalidOperationException(_lastError ?? "Bloomberg Desktop API is unavailable.");
                }

                var service = _services[serviceName];
                var operations = new List<object>();
                foreach (Operation operation in service.Operations)
                {
                    if (!string.IsNullOrWhiteSpace(requestType) &&
                        !operation.Name.ToString().Equals(requestType, StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }

                    operations.Add(DescribeOperation(operation));
                }

                var eventDefinitions = new List<object>();
                foreach (SchemaElementDefinition eventDefinition in service.EventDefinitions)
                {
                    eventDefinitions.Add(DescribeElementDefinition(eventDefinition, 0));
                }

                return new Dictionary<string, object>
                {
                    { "service", serviceName },
                    { "requestType", string.IsNullOrWhiteSpace(requestType) ? null : requestType },
                    { "operations", operations },
                    { "eventDefinitions", eventDefinitions }
                };
            }
        }

        public object BuildRequestTemplate(string serviceName, string requestType, bool includeOptional)
        {
            lock (_sync)
            {
                if (!EnsureServiceLocked(serviceName))
                {
                    throw new InvalidOperationException(_lastError ?? "Bloomberg Desktop API is unavailable.");
                }

                var service = _services[serviceName];
                var definition = FindRequestDefinition(service, requestType);
                if (definition == null)
                {
                    throw new ArgumentException("Bloomberg request schema not found: " + serviceName + " " + requestType);
                }

                var elements = new List<Dictionary<string, object>>();
                var payload = BuildTemplatePayload(definition, "$", includeOptional, elements) as Dictionary<string, object>;
                if (payload == null)
                {
                    payload = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                }
                var requiredPaths = new List<string>();
                var optionalPaths = new List<string>();
                foreach (var element in elements)
                {
                    var target = Convert.ToBoolean(element["required"], CultureInfo.InvariantCulture) ? requiredPaths : optionalPaths;
                    target.Add(Convert.ToString(element["path"], CultureInfo.InvariantCulture));
                }

                var described = DescribeElementDefinition(definition, 0);
                return new Dictionary<string, object>
                {
                    { "status", "success" },
                    { "operation", "template" },
                    { "schema_version", "bbg2pc.request_template.v1" },
                    { "service", serviceName },
                    { "request_type", requestType },
                    { "requestType", requestType },
                    { "include_optional", includeOptional },
                    { "payload", payload },
                    { "elements", elements },
                    { "required_paths", requiredPaths },
                    { "optional_paths", optionalPaths },
                    { "schema_digest", "sha256:" + StableDigest(described) },
                    { "source", "Bloomberg Desktop API requestDefinition" },
                    { "note", "Replace placeholder values before calling bbg_request_validate or bbg_request." }
                };
            }
        }

        public object ReferenceData(IList<string> securities, IList<string> fields, IDictionary<string, string> overrides, int timeoutSeconds)
        {
            return ExecuteRequest("//blp/refdata", "ReferenceDataRequest", request =>
            {
                RequireItems(securities, "securities");
                RequireItems(fields, "fields");

                var requestSecurities = request.GetElement("securities");
                foreach (var security in securities)
                {
                    requestSecurities.AppendValue(security);
                }

                var requestFields = request.GetElement("fields");
                foreach (var field in fields)
                {
                    requestFields.AppendValue(field);
                }

                ApplyOverrides(request, overrides);
            }, timeoutSeconds);
        }

        public object HistoricalData(
            IList<string> securities,
            IList<string> fields,
            string startDate,
            string endDate,
            string periodicity,
            IDictionary<string, string> overrides,
            string adjustment,
            int timeoutSeconds)
        {
            var normalizedAdjustment = NormalizeHistoricalAdjustment(adjustment);
            var adjustmentFlags = HistoricalAdjustmentFlags(normalizedAdjustment);
            var response = ExecuteRequest("//blp/refdata", "HistoricalDataRequest", request =>
            {
                RequireItems(securities, "securities");
                RequireItems(fields, "fields");

                var requestSecurities = request.GetElement("securities");
                foreach (var security in securities)
                {
                    requestSecurities.AppendValue(security);
                }

                var requestFields = request.GetElement("fields");
                foreach (var field in fields)
                {
                    requestFields.AppendValue(field);
                }

                request.Set("startDate", NormalizeBloombergDate(startDate));
                request.Set("endDate", NormalizeBloombergDate(endDate));
                request.Set("periodicitySelection", string.IsNullOrWhiteSpace(periodicity) ? "DAILY" : periodicity.ToUpperInvariant());
                ApplyHistoricalAdjustment(request, adjustmentFlags);
                ApplyOverrides(request, overrides);
            }, timeoutSeconds);
            var map = response as Dictionary<string, object>;
            if (map != null)
            {
                map["adjustment"] = BuildHistoricalAdjustmentMetadata(normalizedAdjustment, adjustmentFlags);
            }
            return response;
        }

        public object IntradayBars(
            string security,
            string eventType,
            int interval,
            string startDateTime,
            string endDateTime,
            bool gapFillInitialBar,
            int timeoutSeconds)
        {
            return ExecuteRequest("//blp/refdata", "IntradayBarRequest", request =>
            {
                RequireText(security, "security");
                if (interval < 1 || interval > 1440)
                {
                    throw new ArgumentException("interval must be between 1 and 1440.");
                }

                request.Set("security", security);
                request.Set("eventType", string.IsNullOrWhiteSpace(eventType) ? "TRADE" : eventType.ToUpperInvariant());
                request.Set("interval", interval);
                request.Set("startDateTime", BlpValueConverter.ToDatetime(startDateTime));
                request.Set("endDateTime", BlpValueConverter.ToDatetime(endDateTime));
                request.Set("gapFillInitialBar", gapFillInitialBar);
            }, timeoutSeconds);
        }

        public object IntradayTicks(
            string security,
            IList<string> eventTypes,
            string startDateTime,
            string endDateTime,
            bool includeConditionCodes,
            bool includeNonPlottableEvents,
            bool includeExchangeCodes,
            bool includeBrokerCodes,
            bool includeRpsCodes,
            bool includeBicMicCodes,
            bool includeTradeTime,
            int timeoutSeconds)
        {
            return ExecuteRequest("//blp/refdata", "IntradayTickRequest", request =>
            {
                RequireText(security, "security");
                RequireItems(eventTypes, "event_types");

                request.Set("security", security);
                var requestEventTypes = request.GetElement("eventTypes");
                foreach (var eventType in eventTypes)
                {
                    requestEventTypes.AppendValue(eventType.ToUpperInvariant());
                }

                request.Set("startDateTime", BlpValueConverter.ToDatetime(startDateTime));
                request.Set("endDateTime", BlpValueConverter.ToDatetime(endDateTime));
                request.Set("includeConditionCodes", includeConditionCodes);
                request.Set("includeNonPlottableEvents", includeNonPlottableEvents);
                request.Set("includeExchangeCodes", includeExchangeCodes);
                request.Set("includeBrokerCodes", includeBrokerCodes);
                request.Set("includeRpsCodes", includeRpsCodes);
                request.Set("includeBicMicCodes", includeBicMicCodes);
                request.Set("includeTradeTime", includeTradeTime);
            }, timeoutSeconds);
        }

        public object ExecuteRawRequest(string serviceName, string requestType, IDictionary<string, object> payload, int timeoutSeconds)
        {
            return ExecuteRequest(serviceName, requestType, request =>
            {
                RequestWriter.ApplyRequestPayload(request, payload);
            }, timeoutSeconds);
        }

        public object ValidateRawRequest(string serviceName, string requestType, IDictionary<string, object> payload)
        {
            var payloadKeys = PayloadKeys(payload);
            lock (_sync)
            {
                if (!EnsureServiceLocked(serviceName))
                {
                    var error = BuildValidationError(
                        "SERVICE_OPEN_FAILED",
                        _lastError ?? "Bloomberg Desktop API is unavailable.",
                        "service",
                        serviceName,
                        "BloombergServiceOpenError");
                    return BuildValidateResponse(serviceName, requestType, false, payloadKeys, new List<Dictionary<string, object>> { error });
                }

                try
                {
                    var service = _services[serviceName];
                    var request = service.CreateRequest(requestType);
                    RequestWriter.ApplyRequestPayload(request, payload);
                    var schemaErrors = ValidatePayloadAgainstRequestDefinition(service, requestType, payload);
                    if (schemaErrors.Count > 0)
                    {
                        return BuildValidateResponse(serviceName, requestType, false, payloadKeys, schemaErrors);
                    }
                }
                catch (Exception ex)
                {
                    var error = BuildValidationErrorFromException(ex);
                    return BuildValidateResponse(serviceName, requestType, false, payloadKeys, new List<Dictionary<string, object>> { error });
                }
            }

            return BuildValidateResponse(serviceName, requestType, true, payloadKeys, new List<Dictionary<string, object>>());
        }

        private static object BuildValidateResponse(
            string serviceName,
            string requestType,
            bool valid,
            List<string> payloadKeys,
            List<Dictionary<string, object>> errors)
        {
            var response = new Dictionary<string, object>
            {
                { "status", "success" },
                { "operation", "validate" },
                { "service", serviceName },
                { "request_type", requestType },
                { "requestType", requestType },
                { "valid", valid },
                { "errors", errors },
                { "payload_keys", payloadKeys },
                { "payloadKeys", payloadKeys },
                { "schema_validation", new Dictionary<string, object>
                    {
                        { "required_checked", true },
                        { "source", "Bloomberg Desktop API requestDefinition" }
                    }
                }
            };
            if (!valid && errors.Count > 0)
            {
                response["error"] = errors[0];
            }
            return response;
        }

        private static List<string> PayloadKeys(IDictionary<string, object> payload)
        {
            var keys = payload == null ? new List<string>() : new List<string>(payload.Keys);
            keys.Sort(StringComparer.OrdinalIgnoreCase);
            return keys;
        }

        private static Dictionary<string, object> BuildValidationError(
            string code,
            string message,
            string path,
            string element,
            string type)
        {
            var error = new Dictionary<string, object>
            {
                { "code", code },
                { "type", type },
                { "message", message }
            };
            if (!string.IsNullOrWhiteSpace(path))
            {
                error["path"] = path;
            }
            if (!string.IsNullOrWhiteSpace(element))
            {
                error["element"] = element;
            }
            return error;
        }

        private static Dictionary<string, object> BuildValidationErrorFromException(Exception ex)
        {
            var message = ex.Message ?? ex.GetType().Name;
            var code = "REQUEST_APPLY_FAILED";
            var path = "";
            var element = "";
            const string marker = "Unknown request element: ";
            var markerIndex = message.IndexOf(marker, StringComparison.OrdinalIgnoreCase);
            if (markerIndex >= 0)
            {
                path = message.Substring(markerIndex + marker.Length).Trim();
                element = LastPathElement(path);
                code = "UNKNOWN_ELEMENT";
            }
            else
            {
                var objectMarker = " must be an object.";
                var arrayMarker = " must be an array.";
                var typeIndex = message.IndexOf(objectMarker, StringComparison.OrdinalIgnoreCase);
                if (typeIndex < 0)
                {
                    typeIndex = message.IndexOf(arrayMarker, StringComparison.OrdinalIgnoreCase);
                }
                if (typeIndex >= 0)
                {
                    path = message.Substring(0, typeIndex).Trim();
                    element = LastPathElement(path);
                    code = "TYPE_MISMATCH";
                }
            }

            return BuildValidationError(code, message, path, element, ex.GetType().Name);
        }

        private static string LastPathElement(string path)
        {
            if (string.IsNullOrWhiteSpace(path))
            {
                return "";
            }
            var cleaned = path.Replace("[]", "");
            var index = cleaned.LastIndexOf('.');
            return index >= 0 ? cleaned.Substring(index + 1) : cleaned;
        }

        private static List<Dictionary<string, object>> ValidatePayloadAgainstRequestDefinition(
            Service service,
            string requestType,
            IDictionary<string, object> payload)
        {
            var errors = new List<Dictionary<string, object>>();
            var definition = FindRequestDefinition(service, requestType);
            if (definition == null)
            {
                return errors;
            }

            ValidateComplexPayload(definition, payload ?? new Dictionary<string, object>(), "$", errors);
            return errors;
        }

        private static SchemaElementDefinition FindRequestDefinition(Service service, string requestType)
        {
            foreach (Operation operation in service.Operations)
            {
                if (operation.Name.ToString().Equals(requestType, StringComparison.OrdinalIgnoreCase))
                {
                    return operation.RequestDefinition;
                }
            }
            return null;
        }

        private static void ValidateComplexPayload(
            SchemaElementDefinition definition,
            IDictionary<string, object> payload,
            string path,
            List<Dictionary<string, object>> errors)
        {
            if (definition == null || definition.TypeDefinition == null || !definition.TypeDefinition.IsComplexType)
            {
                return;
            }

            foreach (SchemaElementDefinition child in definition.TypeDefinition.ElementDefinitions)
            {
                var name = child.Name.ToString();
                var childPath = string.IsNullOrEmpty(path) ? name : path + "." + name;
                object value;
                var present = TryGetPayloadValue(payload, name, out value) && value != null;
                var count = present ? PayloadValueCount(value) : 0;
                var minValues = child.MinValues;
                var maxValues = child.MaxValues;

                if (minValues > 0 && count < minValues)
                {
                    errors.Add(BuildValidationError(
                        "MISSING_REQUIRED_ELEMENT",
                        childPath + " requires at least " + minValues.ToString(CultureInfo.InvariantCulture) + " value(s).",
                        childPath,
                        name,
                        "BloombergRequestValidationError"));
                    continue;
                }

                if (maxValues > 0 && maxValues < int.MaxValue && count > maxValues)
                {
                    errors.Add(BuildValidationError(
                        "TOO_MANY_VALUES",
                        childPath + " allows at most " + maxValues.ToString(CultureInfo.InvariantCulture) + " value(s).",
                        childPath,
                        name,
                        "BloombergRequestValidationError"));
                }

                if (present && child.TypeDefinition != null && child.TypeDefinition.IsComplexType)
                {
                    ValidateNestedComplexPayload(child, value, childPath, errors);
                }
            }
        }

        private static void ValidateNestedComplexPayload(
            SchemaElementDefinition definition,
            object value,
            string path,
            List<Dictionary<string, object>> errors)
        {
            var list = AsNonStringList(value);
            if (list != null)
            {
                for (var index = 0; index < list.Count; index++)
                {
                    var map = list[index] as IDictionary<string, object>;
                    if (map == null)
                    {
                        errors.Add(BuildValidationError(
                            "TYPE_MISMATCH",
                            path + "[" + index.ToString(CultureInfo.InvariantCulture) + "] must be an object.",
                            path + "[" + index.ToString(CultureInfo.InvariantCulture) + "]",
                            "",
                            "BloombergRequestValidationError"));
                        continue;
                    }
                    ValidateComplexPayload(definition, map, path + "[" + index.ToString(CultureInfo.InvariantCulture) + "]", errors);
                }
                return;
            }

            var single = value as IDictionary<string, object>;
            if (single != null)
            {
                ValidateComplexPayload(definition, single, path, errors);
            }
        }

        private static bool TryGetPayloadValue(IDictionary<string, object> payload, string key, out object value)
        {
            if (payload != null && payload.TryGetValue(key, out value))
            {
                return true;
            }

            if (payload != null)
            {
                foreach (var entry in payload)
                {
                    if (entry.Key.Equals(key, StringComparison.OrdinalIgnoreCase))
                    {
                        value = entry.Value;
                        return true;
                    }
                }
            }

            value = null;
            return false;
        }

        private static int PayloadValueCount(object value)
        {
            if (value == null)
            {
                return 0;
            }

            var text = value as string;
            if (text != null)
            {
                return string.IsNullOrWhiteSpace(text) ? 0 : 1;
            }

            var map = value as IDictionary<string, object>;
            if (map != null)
            {
                return 1;
            }

            var list = AsNonStringList(value);
            return list == null ? 1 : list.Count;
        }

        private static List<object> AsNonStringList(object value)
        {
            if (value == null || value is string || value is IDictionary<string, object>)
            {
                return null;
            }

            var enumerable = value as System.Collections.IEnumerable;
            if (enumerable == null)
            {
                return null;
            }

            var list = new List<object>();
            foreach (var item in enumerable)
            {
                list.Add(item);
            }
            return list;
        }

        public void StreamMarketData(
            NetworkStream stream,
            IList<string> securities,
            IList<string> fields,
            IList<string> options,
            int maxEvents,
            int timeoutSeconds)
        {
            RequireItems(securities, "securities");
            RequireItems(fields, "fields");

            if (maxEvents == 0)
            {
                maxEvents = 20;
            }

            if (timeoutSeconds <= 0)
            {
                timeoutSeconds = 30;
            }

            Session session = null;
            var sseStarted = false;

            try
            {
                session = new Session(CreateSessionOptions());
                if (!session.Start())
                {
                    throw new InvalidOperationException("Could not start a Desktop API session for market data streaming.");
                }

                if (!session.OpenService("//blp/mktdata"))
                {
                    throw new InvalidOperationException("Could not open //blp/mktdata for subscriptions.");
                }

                SimpleHttp.WriteSsePrelude(stream);
                sseStarted = true;

                var subscriptions = new List<Subscription>();
                foreach (var security in securities)
                {
                    var subscriptionOptions = options != null && options.Count > 0 ? options : null;
                    subscriptions.Add(
                        subscriptionOptions == null
                            ? new Subscription(security, fields, new CorrelationID(security))
                            : new Subscription(security, fields, subscriptionOptions, new CorrelationID(security)));
                }

                session.Subscribe(subscriptions);

                var startedAtUtc = DateTime.UtcNow;
                var deadlineUtc = startedAtUtc.AddSeconds(timeoutSeconds);
                var dataMessages = 0;
                var totalMessages = 0;

                while (DateTime.UtcNow < deadlineUtc && (maxEvents < 0 || dataMessages < maxEvents))
                {
                    var nextEvent = session.NextEvent(1000);
                    if (nextEvent.Type == Event.EventType.TIMEOUT)
                    {
                        SimpleHttp.WriteSseComment(stream, "heartbeat");
                        continue;
                    }

                    foreach (Message message in nextEvent)
                    {
                        totalMessages++;
                        var envelope = new Dictionary<string, object>
                        {
                            { "eventType", nextEvent.Type.ToString() },
                            { "messageType", message.MessageType.ToString() },
                            { "correlation", CorrelationToObject(message.CorrelationID) },
                            { "payload", ElementMapper.ToObject(message.AsElement) }
                        };

                        SimpleHttp.WriteSseEvent(
                            stream,
                            nextEvent.Type == Event.EventType.SUBSCRIPTION_DATA ? "data" : "status",
                            envelope);

                        if (nextEvent.Type == Event.EventType.SUBSCRIPTION_DATA)
                        {
                            dataMessages++;
                            if (maxEvents > 0 && dataMessages >= maxEvents)
                            {
                                break;
                            }
                        }
                    }
                }

                SimpleHttp.WriteSseEvent(stream, "complete", new Dictionary<string, object>
                {
                    { "ok", true },
                    { "startedAtUtc", startedAtUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "finishedAtUtc", DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) },
                    { "dataMessages", dataMessages },
                    { "totalMessages", totalMessages }
                });
            }
            catch (Exception ex)
            {
                if (!sseStarted)
                {
                    throw;
                }

                try
                {
                    Console.Error.WriteLine("Streaming request error: " + ex);
                    SimpleHttp.WriteSseEvent(stream, "error", BloombergBridgeServer.BuildErrorEnvelope(
                        500,
                        "Bloomberg streaming request failed.",
                        "STREAM_ERROR",
                        "dotnet_sse",
                        true));
                }
                catch
                {
                    // The client may already have disconnected.
                }
            }
            finally
            {
                if (session != null)
                {
                    try
                    {
                        session.Stop();
                    }
                    catch
                    {
                        // Best-effort cleanup only.
                    }
                }
            }
        }

        private object ExecuteRequest(string serviceName, string requestType, Action<Request> configure, int timeoutSeconds)
        {
            EventQueue queue = null;
            var requestSent = false;
            for (var attempt = 0; attempt < 2; attempt++)
            {
                lock (_sync)
                {
                    if (!EnsureServiceLocked(serviceName))
                    {
                        throw new InvalidOperationException(_lastError ?? "Bloomberg Desktop API is unavailable.");
                    }

                    var service = _services[serviceName];
                    var request = service.CreateRequest(requestType);
                    configure(request);

                    queue = new EventQueue();
                    try
                    {
                        _session.SendRequest(request, queue, new CorrelationID(Guid.NewGuid().ToString("N")));
                        requestSent = true;
                        break;
                    }
                    catch (InvalidOperationException ex)
                    {
                        if (attempt == 0 && IsStaleSessionError(ex))
                        {
                            _lastError = ex.Message;
                            ResetSessionLocked();
                            _lastConnectAttemptUtc = DateTime.MinValue;
                            continue;
                        }

                        throw;
                    }
                }
            }

            if (!requestSent || queue == null)
            {
                throw new InvalidOperationException(_lastError ?? "Bloomberg request was not sent.");
            }

            var effectiveTimeoutSeconds = timeoutSeconds <= 0 ? 300 : timeoutSeconds;
            var deadlineUtc = DateTime.UtcNow.AddSeconds(effectiveTimeoutSeconds);
            var messages = new List<object>();
            while (true)
            {
                var remainingMs = (int)Math.Min(10000, Math.Max(1, (deadlineUtc - DateTime.UtcNow).TotalMilliseconds));
                var nextEvent = queue.NextEvent(remainingMs);
                if (nextEvent.Type == Event.EventType.TIMEOUT)
                {
                    if (DateTime.UtcNow >= deadlineUtc)
                    {
                        throw new TimeoutException("Timed out waiting for Bloomberg response after " + effectiveTimeoutSeconds + " seconds.");
                    }

                    continue;
                }

                foreach (Message message in nextEvent)
                {
                    var payload = ElementMapper.ToObject(message.AsElement);
                    var envelope = new Dictionary<string, object>
                    {
                        { "eventType", nextEvent.Type.ToString() },
                        { "messageType", message.MessageType.ToString() },
                        { "payload", payload }
                    };
                    messages.Add(envelope);

                    if (nextEvent.Type == Event.EventType.REQUEST_STATUS &&
                        IsRequestFailure(message.MessageType.ToString()))
                    {
                        throw new InvalidOperationException(
                            "Bloomberg request failed: " + message.MessageType + " " + SerializeForError(payload));
                    }
                }

                if (nextEvent.Type == Event.EventType.RESPONSE)
                {
                    break;
                }
            }

            return new Dictionary<string, object>
            {
                { "service", serviceName },
                { "requestType", requestType },
                { "timeoutSeconds", effectiveTimeoutSeconds },
                { "messages", messages }
            };
        }

        private static bool IsStaleSessionError(InvalidOperationException ex)
        {
            return ex.Message != null &&
                ex.Message.IndexOf("Session Not Started", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        private SessionOptions CreateSessionOptions()
        {
            return new SessionOptions
            {
                ServerHost = "127.0.0.1",
                ServerPort = 8194,
                ClientMode = SessionOptions.ClientModeType.DAPI,
                ConnectTimeout = 2000,
                NumStartAttempts = 1
            };
        }

        private bool EnsureConnectedLocked()
        {
            if (_session != null)
            {
                return true;
            }

            if ((DateTime.UtcNow - _lastConnectAttemptUtc) < TimeSpan.FromSeconds(3))
            {
                return false;
            }

            _lastConnectAttemptUtc = DateTime.UtcNow;
            ResetSessionLocked();

            try
            {
                _session = new Session(CreateSessionOptions());
                if (!_session.Start())
                {
                    _lastError = "Could not start a Desktop API session. Bloomberg Terminal may not be logged in.";
                    ResetSessionLocked();
                    return false;
                }

                _lastError = null;
                return true;
            }
            catch (Exception ex)
            {
                _lastError = ex.Message;
                ResetSessionLocked();
                return false;
            }
        }

        private bool EnsureServiceLocked(string serviceName)
        {
            if (!EnsureConnectedLocked())
            {
                return false;
            }

            Service service;
            if (_services.TryGetValue(serviceName, out service))
            {
                return true;
            }

            try
            {
                if (!_session.OpenService(serviceName))
                {
                    _lastError = "Desktop API session started, but " + serviceName + " could not be opened.";
                    return false;
                }

                _services[serviceName] = _session.GetService(serviceName);
                _lastError = null;
                return true;
            }
            catch (Exception ex)
            {
                _lastError = ex.Message;
                return false;
            }
        }

        private void ResetSessionLocked()
        {
            if (_session != null)
            {
                try
                {
                    _session.Stop();
                }
                catch
                {
                    // Best-effort cleanup only.
                }
            }

            _services.Clear();
            _session = null;
        }

        private static object DescribeOperation(Operation operation)
        {
            var responseDefinitions = new List<object>();
            foreach (SchemaElementDefinition responseDefinition in operation.ResponseDefinitions)
            {
                responseDefinitions.Add(DescribeElementDefinition(responseDefinition, 0));
            }

            return new Dictionary<string, object>
            {
                { "name", operation.Name.ToString() },
                { "description", operation.Description },
                { "requestDefinition", DescribeElementDefinition(operation.RequestDefinition, 0) },
                { "responseDefinitions", responseDefinitions }
            };
        }

        private static object DescribeElementDefinition(SchemaElementDefinition definition, int depth, string path = "$")
        {
            if (definition == null)
            {
                return null;
            }

            var typeDefinition = definition.TypeDefinition;
            var children = new List<object>();
            var childPaths = new List<string>();
            if (typeDefinition != null && typeDefinition.IsComplexType && depth < 8)
            {
                foreach (SchemaElementDefinition child in typeDefinition.ElementDefinitions)
                {
                    var childName = child.Name.ToString();
                    var childPath = string.IsNullOrEmpty(path) ? childName : path + "." + childName;
                    children.Add(DescribeElementDefinition(child, depth + 1, childPath));
                    childPaths.Add(childPath);
                }
            }

            return new Dictionary<string, object>
            {
                { "name", definition.Name.ToString() },
                { "path", path },
                { "required", definition.MinValues > 0 },
                { "description", definition.Description },
                { "status", definition.Status.ToString() },
                { "minValues", definition.MinValues },
                { "maxValues", definition.MaxValues },
                { "datatype", typeDefinition == null ? null : typeDefinition.Datatype.ToString() },
                { "typeName", typeDefinition == null ? null : typeDefinition.Name.ToString() },
                { "isComplex", typeDefinition != null && typeDefinition.IsComplexType },
                { "isArray", IsRepeating(definition) },
                { "childPaths", childPaths },
                { "children", children }
            };
        }

        private static object SummarizeOperation(Operation operation)
        {
            var requestDefinition = DescribeElementDefinition(operation.RequestDefinition, 0);
            var responseDefinitionDigests = new List<string>();
            var responseDefinitionDigestsLegacy = new List<string>();
            foreach (SchemaElementDefinition responseDefinition in operation.ResponseDefinitions)
            {
                var digest = StableDigest(DescribeElementDefinition(responseDefinition, 0));
                responseDefinitionDigests.Add("sha256:" + digest);
                responseDefinitionDigestsLegacy.Add(digest);
            }
            var requestDigest = StableDigest(requestDefinition);
            return new Dictionary<string, object>
            {
                { "name", operation.Name.ToString() },
                { "description", operation.Description },
                { "request_definition_digest", "sha256:" + requestDigest },
                { "requestDefinitionDigest", requestDigest },
                { "response_definition_digests", responseDefinitionDigests },
                { "responseDefinitionDigests", responseDefinitionDigestsLegacy }
            };
        }

        private static object SummarizeEventDefinition(SchemaElementDefinition definition)
        {
            var described = DescribeElementDefinition(definition, 0);
            var digest = StableDigest(described);
            return new Dictionary<string, object>
            {
                { "name", definition.Name.ToString() },
                { "definition_digest", "sha256:" + digest },
                { "digest", digest }
            };
        }

        private static string StableDigest(object payload)
        {
            var serializer = JsonUtil.CreateSerializer();
            var json = serializer.Serialize(payload);
            using (var sha = SHA256.Create())
            {
                var bytes = Encoding.UTF8.GetBytes(json);
                var hash = sha.ComputeHash(bytes);
                var builder = new StringBuilder(hash.Length * 2);
                foreach (var item in hash)
                {
                    builder.Append(item.ToString("x2", CultureInfo.InvariantCulture));
                }
                return builder.ToString();
            }
        }

        private static object BuildTemplatePayload(
            SchemaElementDefinition definition,
            string path,
            bool includeOptional,
            List<Dictionary<string, object>> elements)
        {
            var payload = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
            if (definition == null || definition.TypeDefinition == null || !definition.TypeDefinition.IsComplexType)
            {
                return payload;
            }
            foreach (SchemaElementDefinition child in definition.TypeDefinition.ElementDefinitions)
            {
                var name = child.Name.ToString();
                var childPath = string.IsNullOrEmpty(path) ? name : path + "." + name;
                var required = child.MinValues > 0;
                elements.Add(TemplateElementMetadata(child, childPath, required));
                if (required || includeOptional)
                {
                    var value = TemplateValueForElement(child, childPath, includeOptional, elements);
                    payload[name] = value;
                }
            }
            return payload;
        }

        private static object TemplateValueForElement(
            SchemaElementDefinition definition,
            string path,
            bool includeOptional,
            List<Dictionary<string, object>> elements)
        {
            object value;
            if (definition.TypeDefinition != null && definition.TypeDefinition.IsComplexType)
            {
                value = BuildTemplatePayload(definition, path, includeOptional, elements);
            }
            else
            {
                value = ScalarPlaceholder(definition);
            }

            var isArray = IsRepeating(definition);
            if (!isArray)
            {
                return value;
            }
            var count = Math.Max(1, definition.MinValues);
            var list = new List<object>();
            for (var index = 0; index < count; index++)
            {
                list.Add(value);
            }
            return list;
        }

        private static Dictionary<string, object> TemplateElementMetadata(SchemaElementDefinition definition, string path, bool required)
        {
            var typeDefinition = definition.TypeDefinition;
            return new Dictionary<string, object>
            {
                { "path", path },
                { "name", definition.Name.ToString() },
                { "required", required },
                { "minValues", definition.MinValues },
                { "maxValues", definition.MaxValues },
                { "datatype", typeDefinition == null ? "" : typeDefinition.Datatype.ToString() },
                { "typeName", typeDefinition == null ? "" : typeDefinition.Name.ToString() },
                { "isComplex", typeDefinition != null && typeDefinition.IsComplexType },
                { "isArray", IsRepeating(definition) },
                { "description", definition.Description },
                { "status", definition.Status.ToString() }
            };
        }

        private static bool IsRepeating(SchemaElementDefinition definition)
        {
            if (definition.MaxValues > 1 || definition.MinValues > 1)
            {
                return true;
            }
            var name = definition.Name.ToString();
            return name == "securities" || name == "fields" || name == "id" || name == "overrides" || name == "tableOverrides";
        }

        private static object ScalarPlaceholder(SchemaElementDefinition definition)
        {
            var name = definition.Name.ToString();
            var upperName = name.ToUpperInvariant();
            var datatype = definition.TypeDefinition == null ? "" : definition.TypeDefinition.Datatype.ToString().ToUpperInvariant();
            if (upperName == "SECURITY" || upperName == "SECURITIES")
            {
                return "<security>";
            }
            if (upperName == "FIELD" || upperName == "FIELDS" || upperName == "FIELDID" || upperName == "ID")
            {
                return "<field>";
            }
            if (datatype.Contains("BOOL"))
            {
                return false;
            }
            if (datatype.Contains("INT"))
            {
                return 0;
            }
            if (datatype.Contains("FLOAT") || datatype.Contains("DECIMAL"))
            {
                return 0.0;
            }
            if (datatype == "DATE")
            {
                return "YYYY-MM-DD";
            }
            if (datatype == "DATETIME" || datatype == "TIME")
            {
                return "YYYY-MM-DDTHH:MM:SS";
            }
            return "<" + name + ">";
        }

        private static void ApplyOverrides(Request request, IDictionary<string, string> overrides)
        {
            if (overrides == null || overrides.Count == 0)
            {
                return;
            }

            var requestOverrides = request.GetElement("overrides");
            foreach (var entry in overrides)
            {
                var item = requestOverrides.AppendElement();
                item.SetElement("fieldId", entry.Key);
                item.SetElement("value", entry.Value);
            }
        }

        private static void ApplyHistoricalAdjustment(Request request, IDictionary<string, bool> flags)
        {
            if (flags == null || flags.Count == 0)
            {
                return;
            }

            foreach (var entry in flags)
            {
                request.Set(entry.Key, entry.Value);
            }
        }

        private static string NormalizeHistoricalAdjustment(string adjustment)
        {
            if (string.IsNullOrWhiteSpace(adjustment))
            {
                return null;
            }

            var value = adjustment.Trim().ToLowerInvariant().Replace(" ", "_");
            if (value == "none" || value == "raw" || value == "unadjusted")
            {
                return "raw";
            }
            if (value == "split" || value == "split_adjusted" || value == "split-adjusted")
            {
                return "split";
            }
            if (value == "split_and_dividend" || value == "split+dividend" || value == "split_dividend" || value == "all" || value == "adjusted")
            {
                return "split_and_dividend";
            }
            if (value == "terminal" || value == "terminal_default" || value == "dpdf")
            {
                return "terminal_default";
            }
            throw new ArgumentException("adjustment must be one of: raw, split, split_and_dividend, terminal_default.");
        }

        private static Dictionary<string, bool> HistoricalAdjustmentFlags(string normalizedAdjustment)
        {
            var flags = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            if (normalizedAdjustment == null)
            {
                return flags;
            }
            if (normalizedAdjustment == "raw")
            {
                flags["adjustmentNormal"] = false;
                flags["adjustmentAbnormal"] = false;
                flags["adjustmentSplit"] = false;
                flags["adjustmentFollowDPDF"] = false;
            }
            else if (normalizedAdjustment == "split")
            {
                flags["adjustmentNormal"] = false;
                flags["adjustmentAbnormal"] = false;
                flags["adjustmentSplit"] = true;
                flags["adjustmentFollowDPDF"] = false;
            }
            else if (normalizedAdjustment == "split_and_dividend")
            {
                flags["adjustmentNormal"] = true;
                flags["adjustmentAbnormal"] = true;
                flags["adjustmentSplit"] = true;
                flags["adjustmentFollowDPDF"] = false;
            }
            else if (normalizedAdjustment == "terminal_default")
            {
                flags["adjustmentFollowDPDF"] = true;
            }
            return flags;
        }

        private static Dictionary<string, object> BuildHistoricalAdjustmentMetadata(string normalizedAdjustment, IDictionary<string, bool> flags)
        {
            return new Dictionary<string, object>
            {
                { "policy", normalizedAdjustment ?? "bloomberg_default_unspecified" },
                { "source", "HistoricalDataRequest" },
                { "request_elements", flags == null ? new Dictionary<string, bool>() : new Dictionary<string, bool>(flags, StringComparer.OrdinalIgnoreCase) },
                { "schema_verified", false },
                { "verification_method", "static_mapping_unverified" }
            };
        }

        private static void RequireItems(ICollection<string> items, string name)
        {
            if (items == null || items.Count == 0)
            {
                throw new ArgumentException(name + " must not be empty.");
            }
        }

        private static void RequireText(string value, string name)
        {
            if (string.IsNullOrWhiteSpace(value))
            {
                throw new ArgumentException(name + " must not be empty.");
            }
        }

        private static bool IsRequestFailure(string messageType)
        {
            return messageType != null &&
                   messageType.IndexOf("Failure", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        private static string SerializeForError(object payload)
        {
            if (payload == null)
            {
                return string.Empty;
            }

            try
            {
                return JsonUtil.CreateSerializer().Serialize(payload);
            }
            catch
            {
                return Convert.ToString(payload, CultureInfo.InvariantCulture);
            }
        }

        private static object CorrelationToObject(CorrelationID correlationId)
        {
            if (correlationId == null)
            {
                return null;
            }

            if (correlationId.IsObject)
            {
                return correlationId.Object;
            }

            if (correlationId.IsValue)
            {
                return correlationId.Value;
            }

            return correlationId.ToString();
        }

        private static string NormalizeBloombergDate(string value)
        {
            DateTime parsed;
            if (!DateTime.TryParse(value, CultureInfo.InvariantCulture, DateTimeStyles.AssumeLocal, out parsed) &&
                !DateTime.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed) &&
                !DateTime.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed))
            {
                throw new ArgumentException("Invalid date value: " + value);
            }

            return parsed.ToString("yyyyMMdd", CultureInfo.InvariantCulture);
        }

        public void Dispose()
        {
            lock (_sync)
            {
                ResetSessionLocked();
            }
        }
    }

    internal static class BlpValueConverter
    {
        public static bool ToBool(object value)
        {
            return Convert.ToBoolean(value, CultureInfo.InvariantCulture);
        }

        public static char ToChar(object value)
        {
            var text = Convert.ToString(value, CultureInfo.InvariantCulture);
            if (string.IsNullOrEmpty(text))
            {
                throw new ArgumentException("Character value cannot be empty.");
            }

            return text[0];
        }

        public static int ToInt32(object value)
        {
            return Convert.ToInt32(value, CultureInfo.InvariantCulture);
        }

        public static long ToInt64(object value)
        {
            return Convert.ToInt64(value, CultureInfo.InvariantCulture);
        }

        public static double ToDouble(object value)
        {
            return Convert.ToDouble(value, CultureInfo.InvariantCulture);
        }

        public static float ToSingle(object value)
        {
            return Convert.ToSingle(value, CultureInfo.InvariantCulture);
        }

        public static string ToStringValue(object value)
        {
            return Convert.ToString(value, CultureInfo.InvariantCulture);
        }

        public static byte[] ToByteArray(object value)
        {
            var bytes = value as byte[];
            if (bytes != null)
            {
                return bytes;
            }

            var text = ToStringValue(value);
            return Convert.FromBase64String(text);
        }

        public static Datetime ToDatetime(object value)
        {
            if (value is Datetime)
            {
                return (Datetime)value;
            }

            if (value is DateTime)
            {
                return new Datetime((DateTime)value);
            }

            var text = ToStringValue(value);
            DateTime parsed;
            if (!DateTime.TryParse(
                    text,
                    CultureInfo.InvariantCulture,
                    DateTimeStyles.AllowWhiteSpaces | DateTimeStyles.RoundtripKind,
                    out parsed) &&
                !DateTime.TryParseExact(
                    text,
                    new[] { "yyyy-MM-dd", "yyyyMMdd", "yyyy-MM-ddTHH:mm:ss", "yyyy-MM-ddTHH:mm:ssZ", "yyyy-MM-ddTHH:mm:ss.fff", "yyyy-MM-ddTHH:mm:ss.fffZ" },
                    CultureInfo.InvariantCulture,
                    DateTimeStyles.AllowWhiteSpaces | DateTimeStyles.AssumeUniversal,
                    out parsed))
            {
                throw new ArgumentException("Invalid datetime value: " + text);
            }

            return new Datetime(parsed);
        }
    }

    internal static class RequestWriter
    {
        public static void ApplyRequestPayload(Request request, IDictionary<string, object> payload)
        {
            if (payload == null)
            {
                return;
            }

            foreach (var entry in payload)
            {
                if (!request.HasElement(entry.Key))
                {
                    throw new ArgumentException("Unknown request element: " + entry.Key);
                }

                ApplyToElement(request.GetElement(entry.Key), entry.Value, entry.Key);
            }
        }

        private static void ApplyToElement(Element element, object value, string path)
        {
            if (value == null)
            {
                return;
            }

            if (element.IsArray)
            {
                var items = JsonUtil.AsList(value, path);
                foreach (var item in items)
                {
                    if (element.Datatype == Schema.Datatype.SEQUENCE || element.Datatype == Schema.Datatype.CHOICE)
                    {
                        var child = element.AppendElement();
                        ApplyComplexElement(child, item, path + "[]");
                    }
                    else
                    {
                        AppendScalar(element, item, path);
                    }
                }

                return;
            }

            if (element.IsComplexType)
            {
                ApplyComplexElement(element, value, path);
                return;
            }

            SetScalar(element, value, path);
        }

        private static void ApplyComplexElement(Element element, object value, string path)
        {
            var map = JsonUtil.AsDictionary(value, path);
            foreach (var entry in map)
            {
                if (!element.HasElement(entry.Key))
                {
                    throw new ArgumentException("Unknown request element: " + path + "." + entry.Key);
                }

                ApplyToElement(element.GetElement(entry.Key), entry.Value, path + "." + entry.Key);
            }
        }

        private static void SetScalar(Element element, object value, string path)
        {
            switch (element.Datatype)
            {
                case Schema.Datatype.BOOL:
                    element.SetValue(BlpValueConverter.ToBool(value));
                    return;
                case Schema.Datatype.CHAR:
                    element.SetValue(BlpValueConverter.ToChar(value));
                    return;
                case Schema.Datatype.DATE:
                case Schema.Datatype.DATETIME:
                case Schema.Datatype.TIME:
                    element.SetValue(BlpValueConverter.ToDatetime(value));
                    return;
                case Schema.Datatype.FLOAT32:
                    element.SetValue(BlpValueConverter.ToSingle(value));
                    return;
                case Schema.Datatype.FLOAT64:
                    element.SetValue(BlpValueConverter.ToDouble(value));
                    return;
                case Schema.Datatype.INT32:
                    element.SetValue(BlpValueConverter.ToInt32(value));
                    return;
                case Schema.Datatype.INT64:
                    element.SetValue(BlpValueConverter.ToInt64(value));
                    return;
                case Schema.Datatype.BYTEARRAY:
                    element.SetValue(BlpValueConverter.ToByteArray(value));
                    return;
                case Schema.Datatype.ENUMERATION:
                case Schema.Datatype.STRING:
                    element.SetValue(BlpValueConverter.ToStringValue(value));
                    return;
                default:
                    throw new ArgumentException("Unsupported scalar datatype for " + path + ": " + element.Datatype);
            }
        }

        private static void AppendScalar(Element element, object value, string path)
        {
            switch (element.Datatype)
            {
                case Schema.Datatype.BOOL:
                    element.AppendValue(BlpValueConverter.ToBool(value));
                    return;
                case Schema.Datatype.CHAR:
                    element.AppendValue(BlpValueConverter.ToChar(value));
                    return;
                case Schema.Datatype.DATE:
                case Schema.Datatype.DATETIME:
                case Schema.Datatype.TIME:
                    element.AppendValue(BlpValueConverter.ToDatetime(value));
                    return;
                case Schema.Datatype.FLOAT32:
                    element.AppendValue(BlpValueConverter.ToSingle(value));
                    return;
                case Schema.Datatype.FLOAT64:
                    element.AppendValue(BlpValueConverter.ToDouble(value));
                    return;
                case Schema.Datatype.INT32:
                    element.AppendValue(BlpValueConverter.ToInt32(value));
                    return;
                case Schema.Datatype.INT64:
                    element.AppendValue(BlpValueConverter.ToInt64(value));
                    return;
                case Schema.Datatype.BYTEARRAY:
                    element.AppendValue(BlpValueConverter.ToByteArray(value));
                    return;
                case Schema.Datatype.ENUMERATION:
                case Schema.Datatype.STRING:
                    element.AppendValue(BlpValueConverter.ToStringValue(value));
                    return;
                default:
                    throw new ArgumentException("Unsupported array datatype for " + path + ": " + element.Datatype);
            }
        }
    }

    internal static class ElementMapper
    {
        public static object ToObject(Element element)
        {
            if (element == null || element.IsNull)
            {
                return null;
            }

            if (element.IsArray)
            {
                var list = new List<object>();
                for (var i = 0; i < element.NumValues; i++)
                {
                    list.Add(ValueAt(element, i));
                }

                return list;
            }

            if (element.IsComplexType)
            {
                var map = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                foreach (Element child in element.Elements)
                {
                    map[child.Name.ToString()] = ToObject(child);
                }

                return map;
            }

            return ScalarValue(element);
        }

        private static object ValueAt(Element element, int index)
        {
            if (element.Datatype == Schema.Datatype.SEQUENCE || element.Datatype == Schema.Datatype.CHOICE)
            {
                return ToObject(element.GetValueAsElement(index));
            }

            return ScalarValue(element, index);
        }

        private static object ScalarValue(Element element)
        {
            return ScalarValue(element, -1);
        }

        private static object ScalarValue(Element element, int index)
        {
            switch (element.Datatype)
            {
                case Schema.Datatype.BOOL:
                    return index >= 0 ? element.GetValueAsBool(index) : element.GetValueAsBool();
                case Schema.Datatype.CHAR:
                    return (index >= 0 ? element.GetValueAsChar(index) : element.GetValueAsChar()).ToString();
                case Schema.Datatype.DATE:
                    return FormatDatetime(index >= 0 ? element.GetValueAsDate(index) : element.GetValueAsDate());
                case Schema.Datatype.DATETIME:
                    return FormatDatetime(index >= 0 ? element.GetValueAsDatetime(index) : element.GetValueAsDatetime());
                case Schema.Datatype.TIME:
                    return FormatDatetime(index >= 0 ? element.GetValueAsTime(index) : element.GetValueAsTime());
                case Schema.Datatype.FLOAT32:
                    return index >= 0 ? element.GetValueAsFloat32(index) : element.GetValueAsFloat32();
                case Schema.Datatype.FLOAT64:
                    return index >= 0 ? element.GetValueAsFloat64(index) : element.GetValueAsFloat64();
                case Schema.Datatype.INT32:
                    return index >= 0 ? element.GetValueAsInt32(index) : element.GetValueAsInt32();
                case Schema.Datatype.INT64:
                    return index >= 0 ? element.GetValueAsInt64(index) : element.GetValueAsInt64();
                case Schema.Datatype.BYTEARRAY:
                    return Convert.ToBase64String(index >= 0 ? element.GetValueAsBytes(index) : element.GetValueAsBytes());
                case Schema.Datatype.ENUMERATION:
                    return index >= 0 ? element.GetValueAsString(index) : element.GetValueAsString();
                case Schema.Datatype.STRING:
                default:
                    return index >= 0 ? element.GetValueAsString(index) : element.GetValueAsString();
            }
        }

        private static string FormatDatetime(Datetime value)
        {
            try
            {
                return value.ToSystemDateTime().ToString("o", CultureInfo.InvariantCulture);
            }
            catch
            {
                return value.ToString();
            }
        }
    }

    internal static class JsonUtil
    {
        public static JavaScriptSerializer CreateSerializer()
        {
            return new JavaScriptSerializer
            {
                MaxJsonLength = int.MaxValue,
                RecursionLimit = 128
            };
        }

        public static List<string> ReadStringList(IDictionary<string, object> payload, string key)
        {
            object raw;
            if (!payload.TryGetValue(key, out raw) || raw == null)
            {
                return new List<string>();
            }

            var enumerable = raw as System.Collections.IEnumerable;
            if (enumerable == null || raw is string)
            {
                throw new ArgumentException(key + " must be an array of strings.");
            }

            var items = new List<string>();
            foreach (var item in enumerable)
            {
                if (item == null)
                {
                    continue;
                }

                var text = Convert.ToString(item, CultureInfo.InvariantCulture);
                if (!string.IsNullOrWhiteSpace(text))
                {
                    items.Add(text.Trim());
                }
            }

            return items;
        }

        public static Dictionary<string, string> ReadStringDictionary(IDictionary<string, object> payload, string key)
        {
            object raw;
            if (!payload.TryGetValue(key, out raw) || raw == null)
            {
                return new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            }

            var map = raw as Dictionary<string, object>;
            if (map == null)
            {
                throw new ArgumentException(key + " must be an object.");
            }

            var result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (var entry in map)
            {
                result[entry.Key] = entry.Value == null ? string.Empty : Convert.ToString(entry.Value, CultureInfo.InvariantCulture);
            }

            return result;
        }

        public static Dictionary<string, object> ReadObjectDictionary(IDictionary<string, object> payload, string key)
        {
            object raw;
            if (!payload.TryGetValue(key, out raw) || raw == null)
            {
                return new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
            }

            return AsDictionary(raw, key);
        }

        public static string ReadRequiredString(IDictionary<string, object> payload, string key)
        {
            var value = ReadOptionalString(payload, key, null);
            if (string.IsNullOrWhiteSpace(value))
            {
                throw new ArgumentException(key + " is required.");
            }

            return value;
        }

        public static string ReadOptionalString(IDictionary<string, object> payload, string key, string fallback)
        {
            object raw;
            if (!payload.TryGetValue(key, out raw) || raw == null)
            {
                return fallback;
            }

            var value = Convert.ToString(raw, CultureInfo.InvariantCulture);
            return string.IsNullOrWhiteSpace(value) ? fallback : value;
        }

        public static int ReadOptionalInt(IDictionary<string, object> payload, string key, int fallback)
        {
            object raw;
            if (!payload.TryGetValue(key, out raw) || raw == null)
            {
                return fallback;
            }

            try
            {
                return Convert.ToInt32(raw, CultureInfo.InvariantCulture);
            }
            catch (Exception ex)
            {
                throw new ArgumentException(key + " must be an integer.", ex);
            }
        }

        public static bool ReadOptionalBool(IDictionary<string, object> payload, string key, bool fallback)
        {
            object raw;
            if (!payload.TryGetValue(key, out raw) || raw == null)
            {
                return fallback;
            }

            try
            {
                return Convert.ToBoolean(raw, CultureInfo.InvariantCulture);
            }
            catch (Exception ex)
            {
                throw new ArgumentException(key + " must be a boolean.", ex);
            }
        }

        public static Dictionary<string, object> AsDictionary(object raw, string key)
        {
            var map = raw as Dictionary<string, object>;
            if (map == null)
            {
                throw new ArgumentException(key + " must be an object.");
            }

            return new Dictionary<string, object>(map, StringComparer.OrdinalIgnoreCase);
        }

        public static List<object> AsList(object raw, string key)
        {
            var enumerable = raw as System.Collections.IEnumerable;
            if (enumerable == null || raw is string)
            {
                throw new ArgumentException(key + " must be an array.");
            }

            var list = new List<object>();
            foreach (var item in enumerable)
            {
                list.Add(item);
            }

            return list;
        }
    }

    internal static class NativeLoader
    {
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern bool SetDllDirectory(string lpPathName);

        public static void PrepareBloombergNativePath()
        {
            const string dapiPath = @"C:\blp\DAPI";
            if (Directory.Exists(dapiPath))
            {
                SetDllDirectory(dapiPath);
            }
        }
    }
}
