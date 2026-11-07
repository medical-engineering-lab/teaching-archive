"""快速状态检查。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(
    c,
    "pgrep -f 'compose.*up' > /dev/null && echo BUILDING || echo BUILD_DONE; "
    "tail -2 /root/tams-build-backend.log 2>/dev/null; echo ---; "
    "docker ps --format '{{.Names}} {{.Status}}' | grep tams; echo ---; "
    "docker exec tams-prod-backend-1 soffice --version 2>&1 | head -1",
)
print(text)
c.close()
