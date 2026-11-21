source /mnt/h/档案/.wsl_env
export DATABASE_URL="postgresql+asyncpg://tams:${TAMS_PG_PASSWORD}@127.0.0.1:${TAMS_PG_PORT}/tams"
export JWT_SECRET="${TAMS_JWT_SECRET}"
export ENVIRONMENT=development
export PYTHONPATH=/mnt/h/档案/backend
cd /mnt/h/档案/backend && /opt/tams/venv/bin/python scripts/_diag_college_code_buckets.py
