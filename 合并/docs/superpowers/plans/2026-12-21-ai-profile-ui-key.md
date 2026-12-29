# AI 测验配置页填写 API Key Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有「AI 测验配置」页直接填写 API Key，存入数据库，接口只返回掩码，答题优先使用库中 Key。

**Architecture:** `ai_profile.api_key` 保存密钥原文；`to_dict()` 只暴露 `has_api_key` 和 `api_key_masked`。创建必填 Key，更新时空值保留旧 Key。`AiAnswerService` 按 显式参数 → profile.api_key → 环境变量 读取。

**Tech Stack:** Flask、SQLAlchemy、Vue 3、Ant Design Vue、unittest

## Global Constraints

- 不把 Key 写回 `.env`
- 列表、详情、日志不明文返回完整 Key
- 不改课程绑定方式
- 启动时自动补 `api_key` 列
- 未经用户明确要求，不执行 git commit

---

### Task 1: 掩码与 to_dict

**Files:**
- Modify: `合并/backend/models/ai_profile.py`
- Test: `合并/backend/tests/test_ai_profile.py`

- [ ] 先写失败测试：`mask_api_key('sk-123456abcd') == 'sk-****abcd'`，短 Key 为 `****`，`to_dict()` 不含原文
- [ ] 实现 `mask_api_key`、模型字段和 `to_dict()`

### Task 2: AiAnswerService 优先读库中 Key

**Files:**
- Modify: `合并/backend/services/ai_answer_service.py`
- Test: `合并/backend/tests/test_ai_answer_service.py`

- [ ] 先写失败测试：profile.api_key 优先于环境变量
- [ ] 实现读取顺序

### Task 3: 创建/更新接口处理 Key

**Files:**
- Modify: `合并/backend/routes/ai_profile.py`
- Test: `合并/backend/tests/test_ai_profile.py`

- [ ] 抽出 `apply_api_key(item, data, *, creating)`：创建必填，更新空值保留
- [ ] 创建/更新路由调用该函数

### Task 4: 数据库补列

**Files:**
- Modify: `合并/backend/app.py`
- Modify: `合并/backend/sql/init.sql`
- Create: `合并/backend/sql/migrate_add_ai_profile_api_key.sql`

### Task 5: 前端页面

**Files:**
- Modify: `合并/frontend/src/views/AiProfileList.vue`

- [ ] 弹窗增加 API Key 密码框，列表显示掩码
- [ ] 浏览器验证新增、编辑留空、列表不明文

### Task 6: 回归

- [ ] 运行 `tests.test_ai_profile tests.test_ai_answer_service tests.test_scgx_progress`
