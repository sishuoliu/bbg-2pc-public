from __future__ import annotations

import subprocess
from typing import Any

from bbg2pc.service import bloomberg_service_health, resolve_bloomberg_subprocess_python


def run_doctor() -> dict[str, Any]:
    """Local diagnostics: subprocess Python, ``blpapi`` import, Bloomberg session probe."""
    path, source = resolve_bloomberg_subprocess_python()
    result: dict[str, Any] = {
        "subprocess_python": str(path),
        "subprocess_python_source": source,
        "subprocess_exists": path.exists(),
        "blpapi_import_check": None,
        "bloomberg": None,
    }
    if path.exists():
        completed = subprocess.run(
            [
                str(path),
                "-c",
                "import blpapi; print(getattr(blpapi, '__version__', '') or 'ok')",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        result["blpapi_import_check"] = {
            "ok": completed.returncode == 0,
            "stdout": (completed.stdout or "").strip(),
            "stderr": (completed.stderr or "").strip()[:4000],
        }
    try:
        result["bloomberg"] = bloomberg_service_health()
    except Exception as exc:
        result["bloomberg"] = {"error": str(exc), "session_ok": False}
    return result
