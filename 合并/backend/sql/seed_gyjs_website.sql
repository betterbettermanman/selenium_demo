-- 广元专技培训（GYJS，www.gysjxjy.com 老站）
-- 与端口 90 的广元公需课 GYGX 不是同一站点。
-- 可在网站管理里手动新增，或执行：
--   mysql -u root -p task_manager < backend/sql/seed_gyjs_website.sql

INSERT INTO website (name, code, url, enable_sms_code, remark, create_time, update_time)
SELECT '广元专技培训', 'GYJS', 'https://www.gysjxjy.com/', '0', '老站专技入口，与:90广元公需课不同', NOW(), NOW()
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM website WHERE code = 'GYJS');
