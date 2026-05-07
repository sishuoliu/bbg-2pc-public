#!/usr/bin/env sh
set -eu

BASE_URL="${BBG_API_BASE_URL:-http://127.0.0.1:18787}"
API_TOKEN="${BBG_API_TOKEN:-}"

if [ $# -lt 1 ]; then
  echo "Usage:"
  echo "  $0 health"
  echo "  $0 bdp 'AAPL US Equity' 'PX_LAST,PX_VOLUME'"
  echo "  $0 bdh 'AAPL US Equity' 'PX_LAST' 2026-04-01 2026-04-13"
  echo "  $0 bds 'SPX Index' 'INDX_MEMBERS'"
  exit 1
fi

command_name="$1"
shift

auth_args() {
  if [ -z "$API_TOKEN" ]; then
    echo "BBG_API_TOKEN is not set" >&2
    exit 1
  fi
}

json_array_from_csv() {
  input="$1"
  old_ifs="${IFS}"
  IFS=','
  set -- $input
  IFS="${old_ifs}"
  first=1
  printf '['
  for item in "$@"; do
    trimmed=$(printf '%s' "$item" | sed 's/^ *//; s/ *$//')
    if [ $first -eq 0 ]; then
      printf ','
    fi
    first=0
    escaped=$(printf '%s' "$trimmed" | sed 's/\\/\\\\/g; s/"/\\"/g')
    printf '"%s"' "$escaped"
  done
  printf ']'
}

case "$command_name" in
  health)
    curl -sS "$BASE_URL/healthz"
    ;;
  bdp)
    auth_args
    if [ $# -ne 2 ]; then
      echo "Usage: $0 bdp 'AAPL US Equity' 'PX_LAST,PX_VOLUME'" >&2
      exit 1
    fi
    security_json=$(json_array_from_csv "$1")
    field_json=$(json_array_from_csv "$2")
    payload=$(printf '{"securities":%s,"fields":%s}' "$security_json" "$field_json")
    curl -sS "$BASE_URL/api/v1/bdp" \
      -H "Authorization: Bearer $API_TOKEN" \
      -H "Content-Type: application/json" \
      -d "$payload"
    ;;
  bdh)
    auth_args
    if [ $# -ne 4 ]; then
      echo "Usage: $0 bdh 'AAPL US Equity' 'PX_LAST' 2026-04-01 2026-04-13" >&2
      exit 1
    fi
    security_json=$(json_array_from_csv "$1")
    field_json=$(json_array_from_csv "$2")
    payload=$(printf '{"securities":%s,"fields":%s,"start_date":"%s","end_date":"%s"}' "$security_json" "$field_json" "$3" "$4")
    curl -sS "$BASE_URL/api/v1/bdh" \
      -H "Authorization: Bearer $API_TOKEN" \
      -H "Content-Type: application/json" \
      -d "$payload"
    ;;
  bds)
    auth_args
    if [ $# -ne 2 ]; then
      echo "Usage: $0 bds 'SPX Index' 'INDX_MEMBERS'" >&2
      exit 1
    fi
    security_json=$(json_array_from_csv "$1")
    escaped_field=$(printf '%s' "$2" | sed 's/\\/\\\\/g; s/"/\\"/g')
    payload=$(printf '{"securities":%s,"field":"%s"}' "$security_json" "$escaped_field")
    curl -sS "$BASE_URL/api/v1/bds" \
      -H "Authorization: Bearer $API_TOKEN" \
      -H "Content-Type: application/json" \
      -d "$payload"
    ;;
  *)
    echo "Unknown command: $command_name" >&2
    exit 1
    ;;
esac
