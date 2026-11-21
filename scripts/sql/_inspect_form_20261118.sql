\pset pager off
SELECT id, form_no, name, form_type, form_frequency, theme_code, theme_seq, status
FROM archive_form ORDER BY id LIMIT 12;

SELECT count(*) AS total,
       count(*) FILTER (WHERE status = 1) AS active,
       count(DISTINCT form_type) AS types,
       count(*) FILTER (WHERE theme_code IS NULL) AS no_theme
FROM archive_form;

SELECT DISTINCT form_type FROM archive_form;
