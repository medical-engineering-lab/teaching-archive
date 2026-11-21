#!/bin/bash
source /mnt/h/档案/.wsl_env
PID=$(pgrep -f "uvicorn app.main" | head -1)
DBURL=$(tr '\0' '\n' < /proc/$PID/environ | grep "^DATABASE_URL=" | cut -d= -f2- | sed 's/postgresql+asyncpg/postgresql/')
echo "== queue len again =="
redis-cli -u "$TAMS_REDIS_URL" llen document.office 2>/dev/null
echo "== extract file_ids from first 50 queued tasks =="
redis-cli -u "$TAMS_REDIS_URL" lrange document.office 0 49 2>/dev/null | grep -o '"argsrepr": "\[[0-9]*\]"' | grep -o '[0-9]*' > /tmp_ids.txt 2>/dev/null || true
redis-cli -u "$TAMS_REDIS_URL" lrange document.office 0 49 2>/dev/null | sed -n 's/.*"argsrepr": "\[\([0-9]*\)\]".*/\1/p' > /mnt/h/档案/scripts/_qids.txt
echo "collected ids: $(wc -l < /mnt/h/档案/scripts/_qids.txt)"
echo "== how many of these exist in archive_file, and their status =="
QIDS=$(paste -sd, /mnt/h/档案/scripts/_qids.txt)
psql "$DBURL" -tAc "SELECT conversion_status, count(*) FROM archive_file WHERE id IN ($QIDS) GROUP BY 1;"
psql "$DBURL" -tAc "SELECT count(*) FROM archive_file WHERE id IN ($QIDS);"
echo "== total distinct file_ids across whole queue =="
redis-cli -u "$TAMS_REDIS_URL" lrange document.office 0 -1 2>/dev/null | sed -n 's/.*"argsrepr": "\[\([0-9]*\)\]".*/\1/p' | sort -n | uniq > /mnt/h/档案/scripts/_all_qids.txt
echo "distinct ids in queue: $(wc -l < /mnt/h/档案/scripts/_all_qids.txt), min=$(head -1 /mnt/h/档案/scripts/_all_qids.txt), max=$(tail -1 /mnt/h/档案/scripts/_all_qids.txt)"
ALLIDS=$(paste -sd, /mnt/h/档案/scripts/_all_qids.txt)
psql "$DBURL" -tAc "SELECT 'exists_in_db', count(*) FROM archive_file WHERE id IN ($ALLIDS);"
psql "$DBURL" -tAc "SELECT 'pending_of_these', count(*) FROM archive_file WHERE id IN ($ALLIDS) AND conversion_status='pending';"
