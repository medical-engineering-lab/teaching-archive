
from app.services import archive_entry_service as aes
from tests.test_phase81_archived_write_guard import _archive, _item, _COLLEGE


def test_archived_material_restore_is_available_for_college_admin():
    """Phase 195：归档后本组织管理员恢复编辑/回退能力。"""
    archive, item = _archive(), _item(status="archived")
    assert aes.can_write_entry(_COLLEGE, item, archive) is True
    assert aes.can_edit_maintenance_material(_COLLEGE, item, archive=archive) == (True, None)
    assert aes._restore_review_available(_COLLEGE, archive) is True


def test_restore_blocks_other_amend_submitter():
    archive = _archive(review_kind="ARCHIVE_AMEND_DRAFT", review_submitter_id=99)
    assert not aes._restore_review_available(_COLLEGE, archive)
