"""从正在运行的 uvicorn 进程环境恢复 .wsl_env（DATABASE_URL/JWT_SECRET 等）。"""

from __future__ import annotations

import glob
import re

ENV_PATH = "/mnt/h/档案/.wsl_env"


def find_uvicorn_environ() -> dict[str, str] | None:
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            parts = open(path, "rb").read().split(b"\x00")
        except OSError:
            continue
        if any(b"uvicorn" in p for p in parts) and any(b"app.main:app" in p for p in parts):
            pid = path.split("/")[2]
            try:
                raw = open(f"/proc/{pid}/environ", "rb").read().decode("utf-8", "replace")
            except OSError:
                continue
            env: dict[str, str] = {}
            for item in raw.split("\x00"):
                if "=" in item:
                    key, value = item.split("=", 1)
                    env[key] = value
            return env
    return None


def main() -> int:
    env = find_uvicorn_environ()
    if not env:
        print("RECOVER_FAILED: uvicorn 进程未找到")
        return 1

    db = env.get("DATABASE_URL", "")
    jwt = env.get("JWT_SECRET", "")
    redis = env.get("REDIS_URL", "redis://127.0.0.1:6379/0")

    match = re.match(r".*://[^:]+:([^@]+)@.*", db)
    pgpw = match.group(1) if match else ""
    if not jwt:
        jwt = "local-seed-temp-0123456789abcdef0123456789abcdef"

    lines = [
        "TAMS_PG_HOST=127.0.0.1",
        "TAMS_PG_PORT=5432",
        f"TAMS_PG_PASSWORD={pgpw}",
        f"TAMS_REDIS_URL={redis}",
        f"TAMS_JWT_SECRET={jwt}",
    ]
    with open(ENV_PATH, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")
    print(f"RECOVERED db_len={len(db)} jwt_len={len(jwt)} redis_len={len(redis)} pgpw_len={len(pgpw)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
