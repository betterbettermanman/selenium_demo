-- 国家开放大学（GKXX）网站种子
-- 可在网站管理 UI 手动新增，或执行本脚本：
--   mysql -u root -p task_manager < backend/sql/seed_gkxx_website.sql

INSERT INTO website (name, code, url, enable_sms_code, remark, create_time, update_time)
SELECT '国家开放大学', 'GKXX', 'https://iam.pt.ouchn.cn/am/UI/Login', '0', '登录后按课程ID播放lms未完成视频，极验需人工完成', NOW(), NOW()
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM website WHERE code = 'GKXX');
