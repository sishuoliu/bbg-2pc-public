from bbg2pc import BloombergHttpClient


def main():
    client = BloombergHttpClient.from_env()

    print("health")
    print(client.health())

    print("bdp")
    print(client.bdp(["AAPL US Equity"], ["PX_LAST", "PX_VOLUME"]))

    print("intraday bars")
    print(
        client.intraday_bars(
            security="EURUSD Curncy",
            event_type="BID",
            interval=5,
            start_datetime="2026-04-13T08:00:00Z",
            end_datetime="2026-04-13T09:00:00Z",
        )
    )

    print("mktdata status")
    print(client.mktdata_status())

    print("mktdata stream")
    for event in client.stream_mktdata(["EURUSD Curncy"], ["BID", "ASK"], max_events=2, timeout_seconds=10):
        print(event)


if __name__ == "__main__":
    main()
