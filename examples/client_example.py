from __future__ import annotations

import json

from bbg2pc import BloombergHttpClient


def main() -> None:
    client = BloombergHttpClient.from_env()

    snapshot = client.bdp(
        securities=["AAPL US Equity"],
        fields=["PX_LAST", "PX_VOLUME", "CUR_MKT_CAP"],
    )
    history = client.bdh(
        securities=["AAPL US Equity"],
        fields=["PX_LAST"],
        start_date="2026-03-20",
        end_date="2026-03-26",
    )

    print("BDP snapshot:")
    print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    print()
    print("BDH history:")
    print(json.dumps(history, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
