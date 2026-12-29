-- AI 测验配置与国家开放大学专题测验分析字段
-- 已有数据库执行一次；新库请使用 init.sql。

CREATE TABLE IF NOT EXISTS `ai_profile` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(100) NOT NULL,
  `provider` varchar(32) NOT NULL DEFAULT 'anthropic',
  `model` varchar(128) NOT NULL DEFAULT 'claude-opus-5-5',
  `base_url` varchar(512) DEFAULT NULL,
  `api_key_env` varchar(128) NOT NULL DEFAULT 'ANTHROPIC_API_KEY',
  `api_key` varchar(512) DEFAULT NULL,
  `system_prompt` text DEFAULT NULL,
  `enabled` varchar(8) NOT NULL DEFAULT '1',
  `create_time` datetime DEFAULT NULL,
  `update_time` datetime DEFAULT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

SET @sql = IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='course' AND COLUMN_NAME='ai_profile_id') = 0,
  'ALTER TABLE `course` ADD COLUMN `ai_profile_id` int DEFAULT NULL COMMENT ''AI 测验配置 ID'', ADD INDEX `idx_course_ai_profile` (`ai_profile_id`)',
  'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='task' AND COLUMN_NAME='quiz_analysis_enabled') = 0,
  'ALTER TABLE `task` ADD COLUMN `quiz_analysis_enabled` varchar(8) NOT NULL DEFAULT ''0'' COMMENT ''是否分析专题测验''',
  'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='task' AND COLUMN_NAME='quiz_analysis') = 0,
  'ALTER TABLE `task` ADD COLUMN `quiz_analysis` json DEFAULT NULL COMMENT ''专题测验及 AI 分析结果''',
  'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
