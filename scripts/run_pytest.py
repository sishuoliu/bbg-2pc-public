from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from urllib.request import urlopen


REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / ".pytest-packages"
WHEELHOUSE = REPO_ROOT / ".pytest-bootstrap" / "wheels"
PACKAGES = {
    "pytest": "9.0.3",
    "iniconfig": "2.3.0",
    "packaging": "26.2",
    "pluggy": "1.6.0",
    "pygments": "2.20.0",
    "colorama": "0.4.6",
}


def main(argv: list[str]) -> int:
    ensure_pytest()
    sys.path.insert(0, str(PACKAGE_ROOT))

    import pytest

    args = argv or ["tests", "-p", "no:cacheprovider"]
    return int(pytest.main(args))


def ensure_pytest() -> None:
    if (PACKAGE_ROOT / "_pytest").is_dir():
        return

    PACKAGE_ROOT.mkdir(exist_ok=True)
    WHEELHOUSE.mkdir(parents=True, exist_ok=True)
    for package, version in PACKAGES.items():
        wheel_path = download_wheel(package, version)
        with zipfile.ZipFile(wheel_path) as archive:
            archive.extractall(PACKAGE_ROOT)


def download_wheel(package: str, version: str) -> Path:
    with urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as response:
        data = json.load(response)

    wheels = [
        item
        for item in data["urls"]
        if item["packagetype"] == "bdist_wheel" and item["filename"].endswith("none-any.whl")
    ]
    if not wheels:
        raise RuntimeError(f"No pure Python wheel found for {package}=={version}.")

    wheel = wheels[0]
    wheel_path = WHEELHOUSE / wheel["filename"]
    expected_size = int(wheel.get("size") or 0)
    if wheel_path.exists() and (expected_size == 0 or wheel_path.stat().st_size == expected_size):
        return wheel_path

    print(f"Downloading {wheel['filename']}")
    wheel_path.write_bytes(urlopen(wheel["url"], timeout=60).read())
    return wheel_path


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
