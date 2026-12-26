<template>
  <div>
    <div class="toolbar">
      <span class="hint">可直接填写 API Key，保存后用于答题；列表只显示掩码</span>
      <a-button type="primary" @click="openModal()">新增 AI 配置</a-button>
    </div>
    <a-table :columns="columns" :data-source="items" :loading="loading" row-key="id">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'api_key_masked'">
          {{ record.has_api_key ? record.api_key_masked : '未配置' }}
        </template>
        <template v-if="column.key === 'enabled'">
          <a-tag :color="record.enabled === '1' ? 'green' : 'default'">{{ record.enabled === '1' ? '启用' : '停用' }}</a-tag>
        </template>
        <template v-if="column.key === 'action'">
          <a-space>
            <a-button type="link" size="small" :loading="testingId === record.id" :disabled="!!testingId && testingId !== record.id" @click="testProfile(record)">测试</a-button>
            <a-button type="link" size="small" @click="openModal(record)">编辑</a-button>
            <a-popconfirm title="确定删除该 AI 配置吗？" @confirm="remove(record.id)">
              <a-button type="link" danger size="small">删除</a-button>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <a-modal v-model:open="visible" :title="editingId ? '编辑 AI 配置' : '新增 AI 配置'" :confirm-loading="saving" @ok="submit">
      <a-form layout="vertical">
        <a-form-item label="配置名称" required><a-input v-model:value="form.name" placeholder="例如：四川公需考试答题" /></a-form-item>
        <a-form-item label="服务商" required>
          <a-select v-model:value="form.provider" @change="handleProviderChange">
            <a-select-option value="anthropic">Anthropic</a-select-option>
            <a-select-option value="openai">OpenAI</a-select-option>
            <a-select-option value="openai_compatible">OpenAI-compatible（DeepSeek/通义等）</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="模型" required><a-input v-model:value="form.model" /></a-form-item>
        <a-form-item label="API Key" :required="!editingId">
          <a-input-password
            v-model:value="form.api_key"
            :placeholder="editingId ? '已保存，留空则不修改' : '请输入 API Key'"
            autocomplete="new-password"
          />
        </a-form-item>
        <a-form-item label="API 密钥环境变量名">
          <a-input v-model:value="form.api_key_env" placeholder="库中无 Key 时回退读取该环境变量" />
        </a-form-item>
        <a-form-item label="API 地址（可选）"><a-input v-model:value="form.base_url" placeholder="默认使用官方地址，兼容接口可填自定义地址" /></a-form-item>
        <a-form-item label="系统提示词"><a-textarea v-model:value="form.system_prompt" :rows="4" /></a-form-item>
        <a-form-item label="状态"><a-switch v-model:checked="form.enabled" /></a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import { aiProfileApi } from '../api'

const columns = [
  { title: '名称', dataIndex: 'name', key: 'name' },
  { title: '服务商', dataIndex: 'provider', key: 'provider', width: 140 },
  { title: '模型', dataIndex: 'model', key: 'model', width: 180 },
  { title: '密钥', key: 'api_key_masked', width: 140 },
  { title: '密钥环境变量', dataIndex: 'api_key_env', key: 'api_key_env', width: 180 },
  { title: '状态', key: 'enabled', width: 80 },
  { title: '更新时间', dataIndex: 'update_time', key: 'update_time', width: 180 },
  { title: '操作', key: 'action', width: 180 },
]
const items = ref([])
const loading = ref(false)
const saving = ref(false)
const visible = ref(false)
const editingId = ref(null)
const testingId = ref(null)
const emptyForm = () => ({
  name: '',
  provider: 'anthropic',
  model: 'claude-opus-5-5',
  api_key: '',
  api_key_env: 'ANTHROPIC_API_KEY',
  base_url: '',
  system_prompt: '',
  enabled: true,
})
const form = reactive(emptyForm())

const reset = () => Object.assign(form, emptyForm())
const fetchList = async () => {
  loading.value = true
  try { items.value = (await aiProfileApi.list()).data.list || [] } finally { loading.value = false }
}
const handleProviderChange = (provider) => {
  if (editingId.value) return
  const openai = ['openai', 'openai_compatible'].includes(provider)
  form.model = openai ? 'gpt-4o-mini' : 'claude-opus-5-5'
  form.api_key_env = openai ? 'OPENAI_API_KEY' : 'ANTHROPIC_API_KEY'
}
const openModal = (record = null) => {
  editingId.value = record?.id || null
  reset()
  if (record) {
    Object.assign(form, {
      ...record,
      api_key: '',
      enabled: record.enabled === '1',
    })
  }
  visible.value = true
}
const submit = async () => {
  if (!form.name.trim() || !form.model.trim()) { message.warning('请输入配置名称和模型'); return }
  if (!editingId.value && !form.api_key.trim()) { message.warning('请输入 API Key'); return }
  saving.value = true
  try {
    const payload = { ...form, enabled: form.enabled ? '1' : '0' }
    if (editingId.value && !payload.api_key.trim()) delete payload.api_key
    if (editingId.value) await aiProfileApi.update(editingId.value, payload)
    else await aiProfileApi.create(payload)
    message.success('保存成功'); visible.value = false; fetchList()
  } finally { saving.value = false }
}
const remove = async (id) => { await aiProfileApi.delete(id); message.success('删除成功'); fetchList() }
const testProfile = async (record) => {
  if (testingId.value) return
  testingId.value = record.id
  try {
    const res = await aiProfileApi.test(record.id)
    const data = res.data || {}
    message.success(`测试成功：模型 ${data.model || '-'}，耗时 ${data.elapsed_ms ?? '-'}ms，答案 ${data.answer_text || '-'}`)
  } catch (_error) {
    // 失败原因由接口拦截器统一提示
  } finally {
    testingId.value = null
  }
}
onMounted(fetchList)
</script>

<style scoped>
.toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
.hint { color: #888; }
</style>
