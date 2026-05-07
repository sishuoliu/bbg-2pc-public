using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net.Sockets;
using System.Threading;
using Bloomberglp.Blpapi;

namespace Bbg2Pc
{
    internal sealed class MarketDataHub : IDisposable
    {
        private readonly object _sync = new object();
        private readonly Dictionary<string, MarketDataSubscriptionRegistration> _subscriptions =
            new Dictionary<string, MarketDataSubscriptionRegistration>(StringComparer.OrdinalIgnoreCase);
        private readonly Dictionary<Guid, MarketDataClientConnection> _clients =
            new Dictionary<Guid, MarketDataClientConnection>();
        private readonly AutoResetEvent _wakeEvent = new AutoResetEvent(false);
        private bool _workerStarted;
        private Session _session;
        private bool _serviceReady;
        private bool _disposed;
        private bool _running = true;
        private string _lastError;
        private string _lastDisconnectReason;
        private string _connectionStage = "idle";
        private DateTime _lastConnectAttemptUtc = DateTime.MinValue;
        private DateTime _lastConnectedUtc = DateTime.MinValue;
        private DateTime _lastEventUtc = DateTime.MinValue;
        private DateTime _lastDisconnectedUtc = DateTime.MinValue;
        private DateTime _lastReconnectUtc = DateTime.MinValue;
        private DateTime _lastFailureUtc = DateTime.MinValue;
        private DateTime _workerStartedUtc = DateTime.MinValue;
        private int _connectAttempts;
        private int _successfulConnections;
        private int _reconnectCount;
        private int _disconnectCount;
        private int _consecutiveConnectionFailures;
        private int _totalBroadcastEvents;
        private int _totalBroadcastDataEvents;

        public void StreamToClient(
            NetworkStream stream,
            IList<string> securities,
            IList<string> fields,
            IList<string> options,
            int maxEvents,
            int timeoutSeconds)
        {
            if (stream == null)
            {
                throw new ArgumentNullException("stream");
            }

            var normalizedFields = NormalizeList(fields, true);
            var normalizedOptions = NormalizeList(options, true);
            var registrations = BuildRegistrations(securities, normalizedFields, normalizedOptions);

            if (maxEvents == 0)
            {
                maxEvents = 20;
            }

            if (timeoutSeconds <= 0)
            {
                timeoutSeconds = 30;
            }

            SimpleHttp.WriteSsePrelude(stream);

            var client = new MarketDataClientConnection(
                stream,
                registrations,
                maxEvents,
                timeoutSeconds);

            client.TryWriteEvent("status", new Dictionary<string, object>
            {
                { "ok", true },
                { "registeredAtUtc", DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) },
                { "subscriptionKeys", new List<string>(registrations.Keys) },
                { "maxEvents", maxEvents },
                { "timeoutSeconds", timeoutSeconds }
            }, false);

            RegisterClient(client);

            try
            {
                while (!client.WaitForCompletion(1000))
                {
                    if (client.IsExpired)
                    {
                        client.Complete("timeout");
                        break;
                    }

                    client.MaybeSendHeartbeat();
                }
            }
            finally
            {
                UnregisterClient(client.Id);
                client.Dispose();
            }
        }

        public IDictionary<string, object> GetStatusSnapshot()
        {
            var subscriptions = new List<object>();

            lock (_sync)
            {
                foreach (var registration in _subscriptions.Values)
                {
                    subscriptions.Add(new Dictionary<string, object>
                    {
                        { "key", registration.Key },
                        { "security", registration.Security },
                        { "fields", new List<string>(registration.Fields) },
                        { "options", new List<string>(registration.Options) },
                        { "clientCount", registration.ClientIds.Count },
                        { "isSubscribed", registration.IsSubscribed }
                    });
                }

                return new Dictionary<string, object>
                {
                    { "ok", true },
                    { "sessionReady", _session != null && _serviceReady },
                    { "connectionStage", _connectionStage },
                    { "activeClients", _clients.Count },
                    { "sharedSubscriptions", _subscriptions.Count },
                    { "activeBloombergSubscriptions", CountSubscribedLocked() },
                    { "workerStartedUtc", _workerStartedUtc == DateTime.MinValue ? null : _workerStartedUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "connectAttempts", _connectAttempts },
                    { "successfulConnections", _successfulConnections },
                    { "reconnectCount", _reconnectCount },
                    { "disconnectCount", _disconnectCount },
                    { "consecutiveConnectionFailures", _consecutiveConnectionFailures },
                    { "lastConnectAttemptUtc", _lastConnectAttemptUtc == DateTime.MinValue ? null : _lastConnectAttemptUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "lastError", _lastError },
                    { "lastDisconnectReason", _lastDisconnectReason },
                    { "lastConnectedUtc", _lastConnectedUtc == DateTime.MinValue ? null : _lastConnectedUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "lastDisconnectedUtc", _lastDisconnectedUtc == DateTime.MinValue ? null : _lastDisconnectedUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "lastReconnectUtc", _lastReconnectUtc == DateTime.MinValue ? null : _lastReconnectUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "lastFailureUtc", _lastFailureUtc == DateTime.MinValue ? null : _lastFailureUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "lastEventUtc", _lastEventUtc == DateTime.MinValue ? null : _lastEventUtc.ToString("o", CultureInfo.InvariantCulture) },
                    { "totalBroadcastEvents", _totalBroadcastEvents },
                    { "totalBroadcastDataEvents", _totalBroadcastDataEvents },
                    { "subscriptions", subscriptions }
                };
            }
        }

        private void RegisterClient(MarketDataClientConnection client)
        {
            lock (_sync)
            {
                EnsureWorkerStartedLocked();
                _clients[client.Id] = client;

                foreach (var entry in client.Subscriptions)
                {
                    MarketDataSubscriptionRegistration registration;
                    if (!_subscriptions.TryGetValue(entry.Key, out registration))
                    {
                        registration = entry.Value;
                        _subscriptions[registration.Key] = registration;
                    }

                    registration.ClientIds.Add(client.Id);
                }
            }

            _wakeEvent.Set();
        }

        private void UnregisterClient(Guid clientId)
        {
            lock (_sync)
            {
                RemoveClientLocked(clientId);
            }

            _wakeEvent.Set();
        }

        private void EnsureWorkerStartedLocked()
        {
            if (_workerStarted)
            {
                return;
            }

            _workerStarted = true;
            _workerStartedUtc = DateTime.UtcNow;
            ThreadPool.QueueUserWorkItem(_ => RunLoop());
        }

        private void RunLoop()
        {
            while (_running)
            {
                try
                {
                    ReconcileState();

                    Session sessionSnapshot;
                    lock (_sync)
                    {
                        sessionSnapshot = _session;
                    }

                    if (sessionSnapshot == null)
                    {
                        _wakeEvent.WaitOne(1000);
                        continue;
                    }

                    var nextEvent = sessionSnapshot.NextEvent(1000);
                    if (nextEvent.Type == Event.EventType.TIMEOUT)
                    {
                        CleanupCompletedClients();
                        continue;
                    }

                    _lastEventUtc = DateTime.UtcNow;
                    HandleEvent(nextEvent);
                }
                catch (Exception ex)
                {
                    HandleWorkerFailure(ex);
                    _wakeEvent.WaitOne(2000);
                }
            }

            lock (_sync)
            {
                ResetSessionLocked();
            }
        }

        private void ReconcileState()
        {
            bool hasDemand;
            lock (_sync)
            {
                CleanupCompletedClientsLocked();
                hasDemand = _clients.Count > 0;
            }

            if (!hasDemand)
            {
                lock (_sync)
                {
                    RemoveEmptyRegistrationsLocked();
                    if (_session != null)
                    {
                        NoteDisconnectionLocked("idle_no_clients");
                        ResetSessionLocked();
                        RemoveEmptyRegistrationsLocked();
                    }
                }

                return;
            }

            EnsureSessionReady();

            Session sessionSnapshot;
            var toSubscribe = new List<MarketDataSubscriptionRegistration>();
            var toUnsubscribe = new List<MarketDataSubscriptionRegistration>();

            lock (_sync)
            {
                sessionSnapshot = _session;
                if (sessionSnapshot == null || !_serviceReady)
                {
                    return;
                }

                foreach (var registration in _subscriptions.Values)
                {
                    if (registration.ClientIds.Count > 0 && !registration.IsSubscribed)
                    {
                        toSubscribe.Add(registration);
                    }
                    else if (registration.ClientIds.Count == 0 && registration.IsSubscribed)
                    {
                        toUnsubscribe.Add(registration);
                    }
                }
            }

            if (toUnsubscribe.Count > 0)
            {
                var bloombergSubscriptions = new List<Subscription>();
                foreach (var registration in toUnsubscribe)
                {
                    bloombergSubscriptions.Add(registration.CreateSubscription());
                }

                sessionSnapshot.Unsubscribe(bloombergSubscriptions);

                lock (_sync)
                {
                    foreach (var registration in toUnsubscribe)
                    {
                        registration.IsSubscribed = false;
                        if (registration.ClientIds.Count == 0)
                        {
                            _subscriptions.Remove(registration.Key);
                        }
                    }
                }
            }

            if (toSubscribe.Count > 0)
            {
                var bloombergSubscriptions = new List<Subscription>();
                foreach (var registration in toSubscribe)
                {
                    bloombergSubscriptions.Add(registration.CreateSubscription());
                }

                sessionSnapshot.Subscribe(bloombergSubscriptions);

                lock (_sync)
                {
                    foreach (var registration in toSubscribe)
                    {
                        registration.IsSubscribed = true;
                    }
                }
            }
        }

        public void ResetConnection(string reason)
        {
            lock (_sync)
            {
                NoteDisconnectionLocked(string.IsNullOrWhiteSpace(reason) ? "manual_reset" : reason);
                ResetSessionLocked();
                _connectionStage = "idle";
            }

            _wakeEvent.Set();
        }

        private void EnsureSessionReady()
        {
            var hadPreviousConnection = false;
            lock (_sync)
            {
                if (_session != null && _serviceReady)
                {
                    return;
                }

                if ((DateTime.UtcNow - _lastConnectAttemptUtc) < TimeSpan.FromSeconds(2))
                {
                    return;
                }

                hadPreviousConnection = _lastConnectedUtc != DateTime.MinValue;
                _lastConnectAttemptUtc = DateTime.UtcNow;
                _connectAttempts++;
                _connectionStage = "connecting";
            }

            Session session = null;
            try
            {
                session = new Session(CreateSessionOptions());
                lock (_sync)
                {
                    _connectionStage = "starting_session";
                }
                if (!session.Start())
                {
                    throw new InvalidOperationException("Could not start a Desktop API session for market data.");
                }

                lock (_sync)
                {
                    _connectionStage = "opening_service";
                }
                if (!session.OpenService("//blp/mktdata"))
                {
                    throw new InvalidOperationException("Could not open //blp/mktdata.");
                }

                lock (_sync)
                {
                    ResetSessionLocked();
                    _session = session;
                    _serviceReady = true;
                    _lastConnectedUtc = DateTime.UtcNow;
                    _successfulConnections++;
                    _consecutiveConnectionFailures = 0;
                    _lastError = null;
                    _lastDisconnectReason = null;
                    _connectionStage = "ready";
                    if (hadPreviousConnection)
                    {
                        _reconnectCount++;
                        _lastReconnectUtc = _lastConnectedUtc;
                    }
                    foreach (var registration in _subscriptions.Values)
                    {
                        registration.IsSubscribed = false;
                    }
                }

                session = null;
                BroadcastToAll("status", new Dictionary<string, object>
                {
                    { "eventType", "HUB_STATUS" },
                    { "messageType", "HubConnected" },
                    { "correlation", null },
                    { "payload", new Dictionary<string, object> { { "serviceName", "//blp/mktdata" } } }
                }, false);
            }
            catch (Exception ex)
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

                lock (_sync)
                {
                    _lastError = ex.Message;
                    _lastFailureUtc = DateTime.UtcNow;
                    _consecutiveConnectionFailures++;
                    _connectionStage = "connect_failed";
                    ResetSessionLocked();
                }

                BroadcastToAll(
                    "error",
                    BloombergBridgeServer.BuildErrorEnvelope(
                        503,
                        "Bloomberg market data stream error.",
                        "BLOOMBERG_UNAVAILABLE",
                        "dotnet_sse",
                        true),
                    false);
            }
        }

        private void HandleEvent(Event nextEvent)
        {
            var shouldReconnect = false;

            foreach (Message message in nextEvent)
            {
                var envelope = new Dictionary<string, object>
                {
                    { "eventType", nextEvent.Type.ToString() },
                    { "messageType", message.MessageType.ToString() },
                    { "correlation", CorrelationToObject(message.CorrelationID) },
                    { "payload", ElementMapper.ToObject(message.AsElement) }
                };

                switch (nextEvent.Type)
                {
                    case Event.EventType.SUBSCRIPTION_DATA:
                        BroadcastToSubscription(CorrelationToKey(message.CorrelationID), "data", envelope, true);
                        break;
                    case Event.EventType.SUBSCRIPTION_STATUS:
                        BroadcastToSubscription(CorrelationToKey(message.CorrelationID), "status", envelope, false);
                        if (IsSubscriptionFailure(message.MessageType.ToString()))
                        {
                            MarkSubscriptionInactive(CorrelationToKey(message.CorrelationID));
                        }
                        break;
                    case Event.EventType.SESSION_STATUS:
                    case Event.EventType.SERVICE_STATUS:
                    case Event.EventType.ADMIN:
                        BroadcastToAll("status", envelope, false);
                        if (RequiresReconnect(message.MessageType.ToString()))
                        {
                            shouldReconnect = true;
                        }
                        break;
                    default:
                        BroadcastToAll("status", envelope, false);
                        break;
                }
            }

            CleanupCompletedClients();

            if (shouldReconnect)
            {
                lock (_sync)
                {
                    NoteDisconnectionLocked("session_status_reconnect");
                    ResetSessionLocked();
                    foreach (var registration in _subscriptions.Values)
                    {
                        registration.IsSubscribed = false;
                    }
                }
            }
        }

        private void HandleWorkerFailure(Exception ex)
        {
            lock (_sync)
            {
                _lastError = ex.Message;
                _lastFailureUtc = DateTime.UtcNow;
                _consecutiveConnectionFailures++;
                NoteDisconnectionLocked("worker_failure");
                ResetSessionLocked();
                foreach (var registration in _subscriptions.Values)
                {
                    registration.IsSubscribed = false;
                }
            }

            BroadcastToAll(
                "error",
                BloombergBridgeServer.BuildErrorEnvelope(
                    503,
                    "Bloomberg market data stream error.",
                    "BLOOMBERG_UNAVAILABLE",
                    "dotnet_sse",
                    true),
                false);
        }

        private void BroadcastToSubscription(string subscriptionKey, string eventName, object payload, bool countsAsData)
        {
            List<MarketDataClientConnection> snapshot;
            lock (_sync)
            {
                snapshot = GetClientsForSubscriptionLocked(subscriptionKey);
            }

            foreach (var client in snapshot)
            {
                client.TryWriteEvent(eventName, payload, countsAsData);
            }

            CountBroadcast(snapshot.Count, countsAsData);
        }

        private void BroadcastToAll(string eventName, object payload, bool countsAsData)
        {
            List<MarketDataClientConnection> snapshot;
            lock (_sync)
            {
                snapshot = new List<MarketDataClientConnection>(_clients.Values);
            }

            foreach (var client in snapshot)
            {
                client.TryWriteEvent(eventName, payload, countsAsData);
            }

            CountBroadcast(snapshot.Count, countsAsData);
        }

        private void CleanupCompletedClients()
        {
            lock (_sync)
            {
                CleanupCompletedClientsLocked();
            }
        }

        private void CleanupCompletedClientsLocked()
        {
            var completedIds = new List<Guid>();
            foreach (var client in _clients.Values)
            {
                if (client.IsCompleted)
                {
                    completedIds.Add(client.Id);
                }
            }

            foreach (var clientId in completedIds)
            {
                RemoveClientLocked(clientId);
            }

            RemoveEmptyRegistrationsLocked();
        }

        private void RemoveClientLocked(Guid clientId)
        {
            if (!_clients.ContainsKey(clientId))
            {
                return;
            }

            _clients.Remove(clientId);

            foreach (var registration in _subscriptions.Values)
            {
                registration.ClientIds.Remove(clientId);
            }
        }

        private void RemoveEmptyRegistrationsLocked()
        {
            var emptyKeys = new List<string>();
            foreach (var registration in _subscriptions.Values)
            {
                if (registration.ClientIds.Count == 0 && !registration.IsSubscribed)
                {
                    emptyKeys.Add(registration.Key);
                }
            }

            foreach (var key in emptyKeys)
            {
                _subscriptions.Remove(key);
            }
        }

        private List<MarketDataClientConnection> GetClientsForSubscriptionLocked(string subscriptionKey)
        {
            var snapshot = new List<MarketDataClientConnection>();
            if (string.IsNullOrWhiteSpace(subscriptionKey))
            {
                snapshot.AddRange(_clients.Values);
                return snapshot;
            }

            MarketDataSubscriptionRegistration registration;
            if (!_subscriptions.TryGetValue(subscriptionKey, out registration))
            {
                return snapshot;
            }

            foreach (var clientId in registration.ClientIds)
            {
                MarketDataClientConnection client;
                if (_clients.TryGetValue(clientId, out client))
                {
                    snapshot.Add(client);
                }
            }

            return snapshot;
        }

        private void MarkSubscriptionInactive(string subscriptionKey)
        {
            if (string.IsNullOrWhiteSpace(subscriptionKey))
            {
                return;
            }

            lock (_sync)
            {
                MarketDataSubscriptionRegistration registration;
                if (_subscriptions.TryGetValue(subscriptionKey, out registration))
                {
                    registration.IsSubscribed = false;
                }
            }
        }

        private SessionOptions CreateSessionOptions()
        {
            return new SessionOptions
            {
                ServerHost = "127.0.0.1",
                ServerPort = 8194,
                ClientMode = SessionOptions.ClientModeType.DAPI,
                ConnectTimeout = 2000,
                NumStartAttempts = 1,
                AutoRestartOnDisconnection = false
            };
        }

        private static bool RequiresReconnect(string messageType)
        {
            return string.Equals(messageType, "SessionConnectionDown", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(messageType, "SessionTerminated", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(messageType, "SessionStartupFailure", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(messageType, "ServiceDown", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsSubscriptionFailure(string messageType)
        {
            return string.Equals(messageType, "SubscriptionFailure", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(messageType, "SubscriptionTerminated", StringComparison.OrdinalIgnoreCase);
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

        private static string CorrelationToKey(CorrelationID correlationId)
        {
            var value = CorrelationToObject(correlationId);
            return value == null ? null : value.ToString();
        }

        private static Dictionary<string, MarketDataSubscriptionRegistration> BuildRegistrations(
            IList<string> securities,
            IList<string> fields,
            IList<string> options)
        {
            var registrations = new Dictionary<string, MarketDataSubscriptionRegistration>(StringComparer.OrdinalIgnoreCase);
            var normalizedSecurities = NormalizeList(securities, false);

            if (normalizedSecurities.Count == 0)
            {
                throw new ArgumentException("securities must not be empty.");
            }

            if (fields == null || fields.Count == 0)
            {
                throw new ArgumentException("fields must not be empty.");
            }

            foreach (var security in normalizedSecurities)
            {
                var key = BuildSubscriptionKey(security, fields, options);
                registrations[key] = new MarketDataSubscriptionRegistration(
                    key,
                    security,
                    new List<string>(fields),
                    options == null ? new List<string>() : new List<string>(options));
            }

            return registrations;
        }

        private static List<string> NormalizeList(IList<string> values, bool sort)
        {
            var items = new List<string>();
            if (values == null)
            {
                return items;
            }

            foreach (var value in values)
            {
                if (string.IsNullOrWhiteSpace(value))
                {
                    continue;
                }

                items.Add(value.Trim());
            }

            if (sort)
            {
                items.Sort(StringComparer.OrdinalIgnoreCase);
            }

            return items;
        }

        private static string BuildSubscriptionKey(string security, IList<string> fields, IList<string> options)
        {
            var fieldParts = new List<string>();
            foreach (var field in fields)
            {
                fieldParts.Add(field.ToUpperInvariant());
            }

            var optionParts = new List<string>();
            if (options != null)
            {
                foreach (var option in options)
                {
                    optionParts.Add(option);
                }
            }

            return security + "|f=" + string.Join(",", fieldParts.ToArray()) + "|o=" + string.Join(",", optionParts.ToArray());
        }

        private int CountSubscribedLocked()
        {
            var count = 0;
            foreach (var registration in _subscriptions.Values)
            {
                if (registration.IsSubscribed)
                {
                    count++;
                }
            }

            return count;
        }

        private void CountBroadcast(int recipientCount, bool countsAsData)
        {
            if (recipientCount <= 0)
            {
                return;
            }

            lock (_sync)
            {
                _totalBroadcastEvents += recipientCount;
                if (countsAsData)
                {
                    _totalBroadcastDataEvents += recipientCount;
                }
            }
        }

        private void NoteDisconnectionLocked(string reason)
        {
            if (_session == null)
            {
                return;
            }

            _disconnectCount++;
            _lastDisconnectedUtc = DateTime.UtcNow;
            _lastDisconnectReason = reason;
            _connectionStage = "disconnected";
        }

        private void ResetSessionLocked()
        {
            _serviceReady = false;
            foreach (var registration in _subscriptions.Values)
            {
                registration.IsSubscribed = false;
            }

            if (_session == null)
            {
                return;
            }

            try
            {
                _session.Stop();
            }
            catch
            {
                // Best-effort cleanup only.
            }

            _session = null;
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }

            _disposed = true;
            _running = false;
            _wakeEvent.Set();

            lock (_sync)
            {
                foreach (var client in _clients.Values)
                {
                    client.Complete("server_shutdown");
                }

                NoteDisconnectionLocked("server_shutdown");
                ResetSessionLocked();
                _clients.Clear();
                _subscriptions.Clear();
            }

            _wakeEvent.Close();
        }
    }

    internal sealed class MarketDataSubscriptionRegistration
    {
        public string Key { get; private set; }
        public string Security { get; private set; }
        public IList<string> Fields { get; private set; }
        public IList<string> Options { get; private set; }
        public HashSet<Guid> ClientIds { get; private set; }
        public bool IsSubscribed { get; set; }

        public MarketDataSubscriptionRegistration(string key, string security, IList<string> fields, IList<string> options)
        {
            Key = key;
            Security = security;
            Fields = fields;
            Options = options;
            ClientIds = new HashSet<Guid>();
        }

        public Subscription CreateSubscription()
        {
            if (Options != null && Options.Count > 0)
            {
                return new Subscription(Security, Fields, Options, new CorrelationID(Key));
            }

            return new Subscription(Security, Fields, new CorrelationID(Key));
        }
    }

    internal sealed class MarketDataClientConnection : IDisposable
    {
        private readonly NetworkStream _stream;
        private readonly object _writeSync = new object();
        private readonly ManualResetEventSlim _completed = new ManualResetEventSlim(false);
        private readonly int _maxEvents;
        private readonly DateTime _deadlineUtc;
        private DateTime _lastHeartbeatUtc = DateTime.UtcNow;
        private int _dataMessages;
        private int _totalMessages;
        private bool _isCompleted;

        public Guid Id { get; private set; }
        public IDictionary<string, MarketDataSubscriptionRegistration> Subscriptions { get; private set; }

        public MarketDataClientConnection(
            NetworkStream stream,
            IDictionary<string, MarketDataSubscriptionRegistration> subscriptions,
            int maxEvents,
            int timeoutSeconds)
        {
            _stream = stream;
            _maxEvents = maxEvents;
            _deadlineUtc = DateTime.UtcNow.AddSeconds(timeoutSeconds);
            Id = Guid.NewGuid();
            Subscriptions = subscriptions;
        }

        public bool IsCompleted
        {
            get
            {
                lock (_writeSync)
                {
                    return _isCompleted;
                }
            }
        }

        public bool IsExpired
        {
            get { return DateTime.UtcNow >= _deadlineUtc; }
        }

        public bool WaitForCompletion(int milliseconds)
        {
            return _completed.Wait(milliseconds);
        }

        public void MaybeSendHeartbeat()
        {
            lock (_writeSync)
            {
                if (_isCompleted)
                {
                    return;
                }

                if ((DateTime.UtcNow - _lastHeartbeatUtc) < TimeSpan.FromSeconds(5))
                {
                    return;
                }

                try
                {
                    SimpleHttp.WriteSseComment(_stream, "heartbeat");
                    _lastHeartbeatUtc = DateTime.UtcNow;
                }
                catch
                {
                    CompleteLocked("disconnected", false);
                }
            }
        }

        public void TryWriteEvent(string eventName, object payload, bool countsAsData)
        {
            lock (_writeSync)
            {
                if (_isCompleted)
                {
                    return;
                }

                try
                {
                    SimpleHttp.WriteSseEvent(_stream, eventName, payload);
                    _totalMessages++;
                    _lastHeartbeatUtc = DateTime.UtcNow;
                    if (countsAsData)
                    {
                        _dataMessages++;
                        if (_maxEvents > 0 && _dataMessages >= _maxEvents)
                        {
                            CompleteLocked("max_events", true);
                        }
                    }
                }
                catch
                {
                    CompleteLocked("disconnected", false);
                }
            }
        }

        public void Complete(string reason)
        {
            lock (_writeSync)
            {
                CompleteLocked(reason, true);
            }
        }

        private void CompleteLocked(string reason, bool writeEvent)
        {
            if (_isCompleted)
            {
                return;
            }

            if (writeEvent)
            {
                try
                {
                    SimpleHttp.WriteSseEvent(_stream, "complete", new Dictionary<string, object>
                    {
                        { "ok", true },
                        { "reason", reason },
                        { "dataMessages", _dataMessages },
                        { "totalMessages", _totalMessages },
                        { "finishedAtUtc", DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) }
                    });
                }
                catch
                {
                    // The client may already have disconnected.
                }
            }

            _isCompleted = true;
            _completed.Set();
        }

        public void Dispose()
        {
            _completed.Dispose();
        }
    }
}
