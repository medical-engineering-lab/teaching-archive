"""8.16 前置（只读）：栏目树 vs 表格库 的 form_frequency 差异比对。

用法：python scripts/_deploy_p23_freq_diff.py
只读查询，零风险；产出迁移时「以表格库为准」的分歧面清单。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
code, text = run(c, "grep -E '^POSTGRES_(USER|DB)=' /root/tams-prod/.env")
user = db = "tams"
for line in text.splitlines():
    if line.startswith("POSTGRES_USER="):
        user = line.split("=", 1)[1].strip()
    if line.startswith("POSTGRES_DB="):
        db = line.split("=", 1)[1].strip()

psql = f"docker exec tams-prod-postgres-1 psql -U {user} -d {db}"

steps = [
    (
        "① 两边口径概况（栏目树节点数 / 表格库行数 / 关联数）",
        psql
        + ' -c "SELECT (SELECT count(*) FROM archive_category WHERE deleted_at IS NULL) AS tree_nodes, (SELECT count(*) FROM archive_form WHERE deleted_at IS NULL) AS forms, (SELECT count(*) FROM form_catalog_topic) AS form_topic_rows"',
    ),
    (
        "② 表格库 ↔ 栏目树 关联覆盖率（archive_form.category_id vs form_catalog_topic）",
        psql
        + ' -c "SELECT count(*) AS forms_with_category, (SELECT count(DISTINCT form_id) FROM form_catalog_topic) AS forms_with_topic FROM archive_form WHERE deleted_at IS NULL"',
    ),
    (
        "③ form_frequency 冲突清单（表格库 vs 栏目树，未关联 topic 的用 category_id）",
        psql
        + ' -c "SELECT f.form_no, f.name AS form_name, f.form_frequency AS freq_form, c.code AS cat_code, c.form_frequency AS freq_cat FROM archive_form f JOIN archive_category c ON c.id=f.category_id WHERE f.deleted_at IS NULL AND f.form_frequency IS DISTINCT FROM c.form_frequency ORDER BY f.form_no"',
    ),
    (
        "④ 主题覆盖核对（表格库 topic_code 候选值分布 = 顶层栏目）",
        psql
        + ' -c "SELECT p.code AS topic_code, p.name AS topic_name, count(ft.form_id) AS forms FROM archive_category p LEFT JOIN form_catalog_topic ft ON ft.topic_id=p.id WHERE p.deleted_at IS NULL AND p.level=1 GROUP BY p.code, p.name ORDER BY p.code"',
    ),
]
for title, cmd in steps:
    code, text = run(c, cmd, timeout=120)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
