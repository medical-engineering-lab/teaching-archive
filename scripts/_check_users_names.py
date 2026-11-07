from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
for label, q in [
    ("users", "SELECT id, username, real_name, status FROM sys_user WHERE deleted_at IS NULL ORDER BY id"),
    ("public configs", "SELECT config_key, is_public FROM system_config ORDER BY config_key"),
]:
    code, text = run(c, f'docker exec tams-prod-postgres-1 psql -U tams -d tams -c "{q}"', timeout=120)
    print("=====", label)
    print(text[:1800])
