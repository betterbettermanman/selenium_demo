-- 为已有 ai_profile 表补充 API Key 字段。可重复执行。
SET @sql = IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='ai_profile' AND COLUMN_NAME='api_key') = 0,
  'ALTER TABLE `ai_profile` ADD COLUMN `api_key` varchar(512) DEFAULT NULL COMMENT ''API 密钥''',
  'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
