<!-- frontend/src/views/Admin.vue -->
<template>
  <div class="admin-page">
    <header class="admin-header">
      <div>
        <h2>管理后台</h2>
        <p class="subtitle">共 {{ users.length }} 个用户</p>
      </div>
      <el-button :icon="Refresh" :loading="loading" @click="fetchUsers">刷新</el-button>
    </header>

    <el-table :data="users" v-loading="loading" size="default" class="user-table">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="username" label="用户名" min-width="120" />
      <el-table-column prop="nickname" label="昵称" min-width="120" />
      <el-table-column label="角色" width="90">
        <template #default="{ row }">
          <el-tag :type="row.role === 'admin' ? 'danger' : 'info'" size="small">
            {{ row.role === 'admin' ? '管理员' : '用户' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="密码哈希" min-width="160">
        <template #default="{ row }">
          <el-tooltip :content="row.password_hash" placement="top">
            <span class="hash">{{ row.password_hash.slice(0, 24) }}…</span>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column prop="session_count" label="会话数" width="80" align="center" />
      <el-table-column prop="document_count" label="文档数" width="80" align="center" />
      <el-table-column label="注册时间" width="170">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="90" align="right" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" size="small" text @click="openDetail(row)">详情</el-button>
        </template>
      </el-table-column>
    </el-table>

    <!-- 用户详情抽屉 -->
    <el-drawer v-model="drawerVisible" size="62%" :destroy-on-close="false">
      <template #header>
        <div class="drawer-title">
          <span>{{ detailUser?.nickname }}</span>
          <span class="drawer-sub">@{{ detailUser?.username }} · ID {{ detailUser?.id }}</span>
        </div>
      </template>

      <el-tabs v-model="activeTab">
        <el-tab-pane :label="`会话（${userSessions.length}）`" name="sessions">
          <!-- 会话列表 -->
          <template v-if="!activeSession">
            <el-table :data="userSessions" v-loading="sessionsLoading" size="small">
              <el-table-column prop="title" label="标题" min-width="200" show-overflow-tooltip />
              <el-table-column prop="message_count" label="消息数" width="80" align="center" />
              <el-table-column label="最近活跃" width="170">
                <template #default="{ row }">{{ formatTime(row.updated_at) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="90" align="right">
                <template #default="{ row }">
                  <el-button type="primary" size="small" text @click="openSession(row)">查看</el-button>
                </template>
              </el-table-column>
            </el-table>
            <el-empty v-if="!sessionsLoading && userSessions.length === 0"
                      description="该用户还没有会话" :image-size="60" />
          </template>

          <!-- 对话历史 -->
          <template v-else>
            <div class="thread-toolbar">
              <el-button text :icon="ArrowLeft" @click="activeSession = null">返回会话列表</el-button>
              <span class="thread-title">{{ activeSession.title }}</span>
            </div>
            <div v-if="sessionDocs.length" class="thread-docs">
              <el-tag v-for="d in sessionDocs" :key="d.id" size="small"
                      :type="d.status === 'indexed' ? 'success' : 'warning'" :title="d.filename">
                {{ d.filename }}
              </el-tag>
            </div>
            <div v-loading="messagesLoading" class="thread">
              <div v-for="(m, i) in messages" :key="i" class="thread-msg" :class="m.role">
                <div class="thread-bubble">{{ m.content }}</div>
                <div class="thread-meta">
                  {{ m.role === 'user' ? '用户' : '助手' }} · {{ formatTime(m.created_at) }}
                  <template v-if="m.role === 'assistant' && m.steps">
                    · 步骤 {{ m.steps }} · 工具 {{ m.tool_calls }} 次
                  </template>
                </div>
              </div>
              <el-empty v-if="!messagesLoading && messages.length === 0"
                        description="该会话还没有消息" :image-size="60" />
            </div>
          </template>
        </el-tab-pane>

        <el-tab-pane :label="`知识库（${userDocs.length}）`" name="docs">
          <el-table :data="userDocs" v-loading="docsLoading" size="small">
            <el-table-column prop="filename" label="文件名" min-width="220" show-overflow-tooltip />
            <el-table-column label="大小" width="100">
              <template #default="{ row }">{{ formatSize(row.size) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="上传时间" width="170">
              <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!docsLoading && userDocs.length === 0"
                    description="该用户还没有上传文档" :image-size="60" />
        </el-tab-pane>
      </el-tabs>
    </el-drawer>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, ArrowLeft } from '@element-plus/icons-vue'
import api from '../api'

const users = ref([])
const loading = ref(false)

const drawerVisible = ref(false)
const detailUser = ref(null)
const activeTab = ref('sessions')

const userSessions = ref([])
const sessionsLoading = ref(false)
const userDocs = ref([])
const docsLoading = ref(false)

const activeSession = ref(null)
const messages = ref([])
const messagesLoading = ref(false)
const sessionDocs = ref([])

async function fetchUsers() {
  loading.value = true
  try {
    const { data } = await api.get('/admin/users')
    users.value = data
  } catch (e) {
    ElMessage.error(e.response?.data?.detail || '加载用户列表失败')
  } finally {
    loading.value = false
  }
}

async function openDetail(user) {
  detailUser.value = user
  activeTab.value = 'sessions'
  activeSession.value = null
  drawerVisible.value = true

  sessionsLoading.value = true
  docsLoading.value = true
  api.get(`/admin/users/${user.id}/sessions`)
    .then(({ data }) => { userSessions.value = data })
    .catch(() => { userSessions.value = [] })
    .finally(() => { sessionsLoading.value = false })
  api.get(`/admin/users/${user.id}/documents`)
    .then(({ data }) => { userDocs.value = data })
    .catch(() => { userDocs.value = [] })
    .finally(() => { docsLoading.value = false })
}

async function openSession(s) {
  activeSession.value = s
  messages.value = []
  sessionDocs.value = []
  messagesLoading.value = true
  const uid = detailUser.value.id
  api.get(`/admin/users/${uid}/sessions/${s.id}/documents`)
    .then(({ data }) => { sessionDocs.value = data })
    .catch(() => {})
  try {
    const { data } = await api.get(`/admin/users/${uid}/sessions/${s.id}/messages`)
    messages.value = data
  } catch (e) {
    ElMessage.error('加载对话历史失败')
  } finally {
    messagesLoading.value = false
  }
}

function formatTime(iso) {
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}
function formatSize(bytes) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1024 / 1024).toFixed(1) + ' MB'
}
function statusType(s) {
  return { pending: 'warning', indexed: 'success', failed: 'danger' }[s] || 'info'
}
function statusText(s) {
  return { pending: '待索引', indexed: '已索引', failed: '失败' }[s] || s
}

onMounted(fetchUsers)
</script>

<style scoped>
.admin-page {
  padding: 24px 32px;
  overflow-y: auto;
  height: 100%;
}
.admin-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 16px;
}
.admin-header h2 { margin: 0 0 4px; font-size: 20px; }
.subtitle { margin: 0; color: #8a919f; font-size: 13px; }
.hash {
  font-family: monospace;
  font-size: 12px;
  color: #9ca3af;
  cursor: default;
}
.drawer-title { display: flex; align-items: baseline; gap: 10px; }
.drawer-sub { font-size: 12px; color: #9ca3af; }

.thread-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.thread-title { font-weight: 600; font-size: 14px; }
.thread-docs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 12px;
}
.thread {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 4px 2px;
}
.thread-msg { max-width: 85%; }
.thread-msg.user { align-self: flex-end; text-align: right; }
.thread-msg.assistant { align-self: flex-start; }
.thread-bubble {
  padding: 8px 12px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  text-align: left;
}
.thread-msg.user .thread-bubble { background: #1a73e8; color: #fff; }
.thread-msg.assistant .thread-bubble {
  background: #fff;
  border: 1px solid #e5e7eb;
  color: #1f2329;
}
.thread-meta { font-size: 11px; color: #9ca3af; margin-top: 4px; }
</style>
