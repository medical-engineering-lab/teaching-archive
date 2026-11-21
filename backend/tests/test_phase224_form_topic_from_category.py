"""Phase 224：表格「主题」改为按栏目自动带出（用户裁定：不要每项单独设置）。

起因：用户在表格配置里看到每张表都要单独勾 9 个主题（S1–S9），要求
「主题按照之前分类做就可以，不要每项单独设置」，同时要在列表里**加一列显示主题**。

口径定为：**主题 = 表所在栏目的顶层分类（level=1）** ——
`T02 学院、教研室历届负责人` 挂在 `S1 基本建设` 下，主题就是 `S1 基本建设`，一张表一个主题。

本文件审查：
1) 折算纯函数（父链上溯、层级、防环）；
2) 读路径全部走推导，不再读 `form_catalog_topic`；
3) 回填脚本（把存量映射对齐，供旧的 `topic_id` 筛选参数使用）；
4) 前端：只读「主题」列，不再有勾选弹窗。
"""

from __future__ import annotations

from pathlib import Path

from app.services.form_service import _topic_map_of_categories

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


# (id, parent_id, code, name, level)
S1 = (1, None, "S1", "基本建设", 1)
S2 = (2, None, "S2", "师资队伍", 1)
T01 = (10, 1, "T01", "发展史", 2)
T02 = (11, 1, "T02", "学院、教研室历届负责人", 2)
T11 = (20, 2, "T11", "教师情况统计", 2)


# --------------------------------------------------------------------------- #
# 1) 折算纯函数
# --------------------------------------------------------------------------- #
def test_leaf_maps_to_its_top_level_ancestor() -> None:
    mapping = _topic_map_of_categories([S1, S2, T01, T02, T11])
    assert mapping[11].code == "S1"
    assert mapping[11].name == "基本建设"
    assert mapping[20].code == "S2"


def test_top_level_itself_maps_to_itself() -> None:
    mapping = _topic_map_of_categories([S1, T01])
    assert mapping[1].code == "S1"


def test_three_level_chain_walks_all_the_way_up() -> None:
    """万一将来栏目树多一层（level=3），也要走到 level=1，而不是停在中间。"""
    deep = [(99, 11, "T99", "深层", 3)]
    mapping = _topic_map_of_categories([S1, T02, *deep])
    assert mapping[99].code == "S1"


def test_cycle_does_not_hang() -> None:
    """脏数据成环（A→B→A）时宁可没有主题，也不能死循环把接口拖死。"""
    a = (1, 2, "S1", "甲", 2)
    b = (2, 1, "S2", "乙", 2)
    mapping = _topic_map_of_categories([a, b])
    assert mapping == {}


def test_orphan_parent_yields_no_topic() -> None:
    orphan = (77, 404, "T77", "野孩子", 2)
    mapping = _topic_map_of_categories([S1, orphan])
    assert 77 not in mapping


def test_empty_input() -> None:
    assert _topic_map_of_categories([]) == {}


# --------------------------------------------------------------------------- #
# 2) 读路径一律推导
# --------------------------------------------------------------------------- #
def test_list_forms_uses_derived_topics() -> None:
    service = _read("backend/app/services/form_service.py")
    assert "topic_map = await topics_of_forms(session, list(rows))" in service
    # 旧的多对多读取不能再出现在 list_forms 里
    assert "topics_for_forms(\n        session, [r.id for r in reads]" not in service


def test_detail_uses_derived_topics() -> None:
    service = _read("backend/app/services/form_service.py")
    assert "base.topics = (await topics_of_forms(session, [form])).get(form.id, [])" in service


def test_only_write_path_still_touches_join_table() -> None:
    """`form_catalog_topic` 只剩兼容写路径；读一律推导，避免两套口径。"""
    service = _read("backend/app/services/form_service.py")
    assert service.count("list_topics_for_form") == 1, "应只剩 replace_form_topics 里的那一次"


def test_topic_repository_query_is_batched() -> None:
    """81 张表不能各查一次栏目 —— 先取全量 brief，再在内存里上溯。"""
    repo = _read("backend/app/repositories/category_repository.py")
    assert "async def list_brief" in repo
    service = _read("backend/app/services/form_service.py")
    assert service.count("category_repository.list_brief(session)") == 1


# --------------------------------------------------------------------------- #
# 3) 回填脚本
# --------------------------------------------------------------------------- #
def test_backfill_script_is_dry_run_by_default() -> None:
    script = _read("backend/scripts/backfill_form_topics.py")
    assert "--apply" in script
    assert script.index("if not args.apply") < script.index("await session.commit()")


def test_backfill_script_maps_to_level_one() -> None:
    script = _read("backend/scripts/backfill_form_topics.py")
    assert "if cursor.level <= 1:" in script
    assert "FormCatalogTopic(form_id=form.id, topic_id=want.id)" in script


# --------------------------------------------------------------------------- #
# 4) 前端
# --------------------------------------------------------------------------- #
def test_table_shows_readonly_topic_column() -> None:
    view = _read("frontend/src/views/ConfigCenterView.vue").replace("\r\n", "\n")
    assert 'label="主题"' in view
    assert "topicLabelOf(row)" in view
    assert "return topic ? `${topic.code} ${topic.name}` : '—'" in view


def test_no_per_form_topic_dialog_anymore() -> None:
    view = _read("frontend/src/views/ConfigCenterView.vue").replace("\r\n", "\n")
    for gone in ("openTopicDialog", "topicVisible", "saveTopics", "编辑主题", "一张表可归属多个主题"):
        assert gone not in view, f"逐表设置主题的残留：{gone}"
