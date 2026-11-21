-- 2026-11-17：补一张「教案」在线表格（T42），挂栏目 42「教学制度与记录 / 教案书写制度及教案」
--
-- 背景：演示库的表库只有 5 张试点表（T01 / T11 / T18-1 / T26 / T56），没有教案。
-- 而「教研室主任分配给教师 → 教师填写教案 → 主任审核」这条动线必须有在线表格才走得通，
-- 所以这里按表库既有结构补一张（**幂等**：重复执行不会重复插入）。
--
-- 执行：su - postgres -c 'psql -d tams -f /mnt/h/档案/scripts/sql/2026-11-17-form-t42-lesson-plan.sql'

DO $$
DECLARE
    v_form_id    bigint;
    v_version_id bigint;
BEGIN
    SELECT id INTO v_form_id FROM archive_form WHERE form_no = 'T42';

    IF v_form_id IS NULL THEN
        INSERT INTO archive_form (form_no, name, form_type, form_frequency, category_id, status, remark)
        VALUES (
            'T42',
            '教案（演示表）',
            'doc',
            'semester',
            42,
            1,
            '2026-11-17 演示用：教研室主任分配给教师在线填写教案，主任审核归档'
        )
        RETURNING id INTO v_form_id;
        RAISE NOTICE '已创建表 T42，form_id=%', v_form_id;
    ELSE
        RAISE NOTICE '表 T42 已存在，form_id=%（跳过创建）', v_form_id;
    END IF;

    SELECT id INTO v_version_id
      FROM archive_form_version
     WHERE form_id = v_form_id AND version_no = 1;

    IF v_version_id IS NULL THEN
        INSERT INTO archive_form_version (form_id, version_no, status)
        VALUES (v_form_id, 1, 1)
        RETURNING id INTO v_version_id;
        RAISE NOTICE '已创建版本 v1，version_id=%', v_version_id;
    END IF;

    INSERT INTO archive_form_field (version_id, key, label, field_type, required, sort_order)
    SELECT v_version_id, f.key, f.label, f.field_type, f.required, f.sort_order
      FROM (VALUES
            ('course_name',  '课程名称',       'text',     TRUE,  0),
            ('teach_object', '授课对象',       'text',     TRUE,  1),
            ('hours',        '学时',           'number',   FALSE, 2),
            ('objective',    '教学目标',       'textarea', TRUE,  3),
            ('key_points',   '教学重点与难点', 'textarea', FALSE, 4),
            ('process',      '教学过程设计',   'textarea', TRUE,  5),
            ('homework',     '作业与思考题',   'textarea', FALSE, 6)
           ) AS f(key, label, field_type, required, sort_order)
     WHERE NOT EXISTS (
            SELECT 1 FROM archive_form_field w
             WHERE w.version_id = v_version_id AND w.key = f.key
           );

    RAISE NOTICE '表 T42 字段数=%',
        (SELECT count(*) FROM archive_form_field WHERE version_id = v_version_id);
END $$;
