#!/bin/bash
cd /mnt/h/档案
/opt/tams/venv/bin/python scripts/verify_real_roster.py
echo "==============="
/opt/tams/venv/bin/python scripts/verify_coverage_api.py 2>&1 | head -14
