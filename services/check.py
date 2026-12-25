"""One-shot probe. The parent owns the process group and hard deadline."""

import json
import sys
from statistics import median

from .xray import ValidationError, XrayValidator


def main() -> None:
    data = json.load(sys.stdin)
    core = XrayValidator()
    result: dict[str, object] = dict(
        status="ERROR", valid=None, total=0, success=0, latency_ms=None, attempts=[]
    )
    try:
        core.validate_config(data["version"], data["config"])
        result["valid"] = True
        attempts = core.probe(**data)
        ok = [a["elapsed_ms"] for a in attempts if a["elapsed_ms"] is not None]
        latency = median(ok) if ok else None
        status = (
            "DOWN"
            if latency is None
            else "DEGRADED"
            if latency > 1000 or len(ok) < len(attempts)
            else "UP"
        )
        result.update(
            status=status,
            total=len(attempts),
            success=len(ok),
            latency_ms=latency,
            attempts=attempts,
            message=next(
                (a["error"] for a in attempts if a["error"]),
                "Высокая задержка"
                if status == "DEGRADED"
                else "Соединение установлено",
            ),
        )
    except ValidationError as exc:
        result.update(valid=False, message=str(exc))
    except Exception as exc:
        result["message"] = type(exc).__name__
    print(json.dumps(result))


if __name__ == "__main__":
    main()
