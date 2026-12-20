"""Start the local browser API only with the locked ASGI stack."""

import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check_runtime():
    pins = (ROOT / "nexus_backend/requirements.lock").read_text(encoding="utf-8").splitlines()
    for package in ("fastapi", "starlette", "uvicorn"):
        expected = next((p.split("==", 1)[1] for p in pins if p.startswith(package + "==")), None)
        try:
            actual = version(package)
        except PackageNotFoundError:
            actual = "missing"
        if actual != expected:
            raise SystemExit(
                f"E2E API: {package} {actual}, expected {expected}. Install nexus_backend/requirements.lock in .venv."
            )


if __name__ == "__main__":
    check_runtime()
    sys.path.insert(0, str(ROOT))
    from uvicorn import main

    main()
