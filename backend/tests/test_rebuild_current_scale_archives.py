from __future__ import annotations

import datetime as dt

from scripts.rebuild_current_scale_archives import (
    ACTION_ARCHIVED,
    ACTION_DRAFT,
    ACTION_SUBMITTED,
    FieldInfo,
    FormInfo,
    PersonInfo,
    RebuildContext,
    build_content,
    build_plan,
    summarize_plan,
)


def _ctx() -> RebuildContext:
    forms = tuple(
        FormInfo(
            form_id=i + 1,
            name=f"表{i + 1}",
            form_type="doc",
            category_id=10 + i,
            version_id=100 + i,
            fields=(),
        )
        for i in range(81)
    )
    teachers = tuple(PersonInfo(i + 1, f"教师{i + 1}") for i in range(8))
    return RebuildContext(
        forms=forms,
        teachers=teachers,
        room_id=3,
        college_id=1,
        room_name="软件教研室",
        college_name="计算机学院",
        super_id=4,
        reviewer_id=7,
        reviewer_name="测试审核人",
        academic_end={year: dt.date(year, 8, 31) for year in (2024, 2025, 2026)},
    )


def test_plan_matches_current_scale_and_status_distribution() -> None:
    summary = summarize_plan(build_plan(_ctx()))
    assert summary["archives"] == 298
    assert summary["maintenance"] == 243
    assert summary["project"] == 55
    assert summary["materials"] == 407
    assert summary["status"] == {
        ACTION_ARCHIVED: 199,
        ACTION_DRAFT: 98,
        ACTION_SUBMITTED: 1,
    }


def test_repeating_content_cycles_real_people_and_keeps_types() -> None:
    form = FormInfo(
        form_id=2,
        name="学院、教研室历届负责人",
        form_type="repeating",
        category_id=11,
        version_id=101,
        fields=(
            FieldInfo("name", "姓名", "text", False, {}),
            FieldInfo("gender", "性别", "text", False, {}),
            FieldInfo("graduates", "毕业生数", "number", False, {}),
            FieldInfo("tenure", "任职起止时间", "text", False, {}),
        ),
    )
    ctx = _ctx()
    content = build_content(
        form,
        year=2024,
        seq=1,
        owner=ctx.teachers[0].name,
        members=(ctx.teachers[0],),
        people_pool=ctx.teachers,
    )
    rows = content["rows"]
    assert len(rows) == 3
    assert len({row["name"] for row in rows}) == 3
    assert all(isinstance(row["graduates"], int) for row in rows)
    assert all("至今" in row["tenure"] for row in rows)


def test_matrix_content_skips_auto_computed_columns() -> None:
    form = FormInfo(
        form_id=11,
        name="教师情况统计",
        form_type="matrix",
        category_id=20,
        version_id=110,
        fields=(
            FieldInfo(
                "stats",
                "教师情况统计",
                "matrix",
                False,
                {
                    "rows": ["正高", "副高"],
                    "columns": ["人数", "合计", "占比%"],
                    "auto_compute": True,
                },
            ),
        ),
    )
    ctx = _ctx()
    content = build_content(
        form,
        year=2024,
        seq=1,
        owner=ctx.teachers[0].name,
        members=(ctx.teachers[0],),
        people_pool=ctx.teachers,
    )
    assert set(content["cells"]) == {"正高__人数", "副高__人数"}
