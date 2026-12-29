# AI 测验配置页填写 API Key 设计

日期：2026-12-21  
状态：已确认（待实现）

## 背景

系统已有「AI 测验配置」页面和 `ai_profile` 表，可维护名称、服务商、模型、API 地址。API Key 目前只从 `backend/.env` 按 `api_key_env` 读取，页面不能直接填写密钥。四川公需考试和 GKXX 测验都依赖这套配置。

## 目标

1. 继续使用现有「AI 测验配置」页面，不另做新菜单。
2. 新增 / 编辑时可填写 API Key。
3. Key 保存到数据库 `ai_profile.api_key`。
4. 列表和编辑接口不明文返回完整 Key，只返回是否已配置和掩码。
5. 答题时优先使用库中的 Key；库中为空时回退到环境变量，兼容旧配置。

## 非目标

- 不把 Key 写回 `.env`。
- 不在列表、日志、任务详情中输出完整 Key。
- 不改课程绑定 `ai_profile_id` 的方式。
- 不做独立的连通性测试按钮。

## 数据

`ai_profile` 新增字段：

- `api_key`：`varchar(512)`，可空，保存密钥原文。

启动时 `_ensure_ai_quiz_columns` 自动补列。`init.sql` 与迁移 SQL 同步该字段。

## 接口

`to_dict()` 不返回 `api_key` 原文，改为：

- `has_api_key`：库中是否已有非空 Key
- `api_key_masked`：有 Key 时显示掩码，例如 `sk-****abcd`；长度不足 8 时显示 `****`

创建：

- `api_key` 必填，去掉首尾空白后不能为空。

更新：

- 请求里不传 `api_key`，或传空字符串：保留原 Key。
- 传入非空 `api_key`：覆盖保存。

列表和详情都只返回掩码字段。

## 页面

在现有新增 / 编辑弹窗中，「API 密钥环境变量名」下方增加「API Key」密码框。

- 新增：必填。
- 编辑：占位提示「已保存，留空则不修改」；输入框不回填完整 Key。
- 列表增加「密钥」列，显示掩码或「未配置」。
- 「API 密钥环境变量名」保留，作为库中无 Key 时的回退。

## 答题读取顺序

`AiAnswerService` 读取 Key 的顺序：

1. 构造参数显式传入的 `api_key`
2. `profile.api_key`
3. 环境变量 `profile.api_key_env`

三者都空时，仍报未配置对应密钥。

## 测试

- `to_dict()` 不含 `api_key` 原文，掩码规则正确。
- 更新时空 Key 不覆盖旧值。
- `AiAnswerService` 优先使用 `profile.api_key`，没有时再用环境变量。
- 页面可新增带 Key 的配置，编辑留空后旧 Key 仍可用。
