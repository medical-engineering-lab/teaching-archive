"""Phase 22.9：表单配置完整性门禁测试（包装 scripts/check_form_completeness.py）。

CLI 同款检查在 CI 中直接跑（`python scripts/check_form_completeness.py` 退出码 0）；
此处固化为 pytest 断言，任何配置回退（字段缺失/类型非法/模板覆盖回退）立即红灯。
"""

from __future__ import annotations

from scripts.check_form_completeness import run_checks


def test_completeness_gate_all_pass() -> None:
    """16 项完整性检查全绿（目录/字段/特殊规则/模板与PDF）。"""
    report = run_checks()
    failures = [f"{r.name}: {r.detail}" for r in report.failures]
    assert report.passed, f"完整性门禁失败 {len(failures)} 项: {failures}"
    assert report.total >= 16
    # 对账说明必须解释 85 vs 81，防止误报缺表
    assert any("85" in note and "81" in note for note in report.notes)
