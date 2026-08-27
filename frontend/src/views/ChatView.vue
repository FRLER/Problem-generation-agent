<template>
  <div class="chat-page">
    <!-- 顶部栏 -->
    <div class="chat-header">
      <div class="header-left">
        <h1>QuestionForge</h1>
        <p>智能题目生成平台</p>
      </div>

      <div class="header-right">
        <el-button plain @click="handleMockUpload">上传文件</el-button>
        <el-button type="danger" plain @click="handleLogout">退出登录</el-button>
      </div>
    </div>

    <!-- 聊天主体 -->
    <div class="chat-main">
      <div class="message-box" ref="messageBoxRef">
        <template v-if="messageList.length > 0">
          <div
            v-for="item in messageList"
            :key="item.id"
            class="message-row"
            :class="item.role === 'user' ? 'user-row' : 'assistant-row'"
          >
            <div
              class="message-bubble"
              :class="item.role === 'user' ? 'user-bubble' : 'assistant-bubble'"
            >
              <div class="message-role">
                {{ item.role === 'user' ? '我' : 'AI' }}
              </div>
              <div v-if="item.agentStatus" class="agent-status">
                <span class="agent-status-dot"></span>
                {{ item.agentStatus }}
              </div>
              <div v-if="item.questionSet" class="question-set">
                <div class="question-meta">
                  <span>难度：{{ item.questionSet.difficulty }}</span>
                  <span>知识点：{{ item.questionSet.knowledge_points.join('、') || '未识别' }}</span>
                </div>
                <section
                  v-for="(question, index) in item.questionSet.questions"
                  :key="index"
                  class="question-card"
                >
                  <h3>第 {{ index + 1 }} 题 · {{ question.question_type }}</h3>
                  <p class="question-stem">{{ question.stem }}</p>
                  <ul v-if="question.options.length" class="question-options">
                    <li v-for="(option, optionIndex) in question.options" :key="optionIndex">
                      {{ option }}
                    </li>
                  </ul>
                  <p><strong>答案：</strong>{{ question.answer }}</p>
                  <p><strong>解析：</strong>{{ question.analysis }}</p>
                </section>
                <p v-if="!item.questionSet.review_passed" class="review-warning">
                  审核提示：{{ item.questionSet.review_feedback }}
                </p>
              </div>
              <div v-else class="message-content">
                {{ item.content }}
              </div>
            </div>
          </div>
        </template>

        <el-empty
          v-else
          description="还没有消息，开始提问吧"
        />
      </div>

      <!-- 输入区 -->
      <div class="chat-input-area">
        <el-input
          v-model="inputValue"
          type="textarea"
          :rows="3"
          resize="none"
          placeholder="请输入你的问题..."
          :disabled="isSending"
          @keyup.enter="handleEnter"
        />
        <div class="input-actions">
          <div class="input-options">
            <span class="tips">按 Enter 发送，Shift + Enter 换行</span>
            <label class="question-count-label">
              生成数量
              <el-select v-model="questionCount" :disabled="isSending" size="small" class="question-count-select">
                <el-option v-for="count in 5" :key="count" :label="`${count} 道`" :value="count" />
              </el-select>
            </label>
          </div>
          <el-button type="primary" :loading="isSending" @click="handleSend">发送</el-button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { nextTick, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { removeToken } from '../utils/auth'
import { analyseStream } from '../api/agent'

const router = useRouter()

const inputValue = ref('')
const messageBoxRef = ref(null)
const isSending = ref(false)
const questionCount = ref(3)

const messageList = ref([
  {
    id: 1,
    role: 'assistant',
    content: '你好，我是 QuestionForge 助手。你可以输入题目需求，我会帮你生成内容。'
  }
])

const getSessionId = () => {
  const saved = localStorage.getItem('chat_session_id')
  if (saved) return Number(saved)
  const sessionId = Date.now()
  localStorage.setItem('chat_session_id', String(sessionId))
  return sessionId
}

// 滚动到底部
const scrollToBottom = async () => {
  await nextTick()
  if (messageBoxRef.value) {
    messageBoxRef.value.scrollTop = messageBoxRef.value.scrollHeight
  }
}

// 发送消息
const handleSend = async () => {
  const text = inputValue.value.trim()

  if (!text) {
    ElMessage.warning('请输入内容后再发送')
    return
  }
  if (isSending.value) return

  // 先追加用户消息
  messageList.value.push({
    id: Date.now(),
    role: 'user',
    content: text
  })

  const userText = text
  inputValue.value = ''
  isSending.value = true

  const assistantMessage = reactive({
    id: Date.now() + 1,
    role: 'assistant',
    content: '',
    agentStatus: 'Supervisor 正在分析任务…'
  })
  messageList.value.push(assistantMessage)

  await scrollToBottom()

  try {
    await analyseStream({
      session_id: getSessionId(),
      text: userText,
      question_count: questionCount.value
    }, async (event) => {
      if (event.type === 'agent_status') {
        assistantMessage.agentStatus = `${event.agent} 正在工作…`
      } else if (event.type === 'final_chunk') {
        assistantMessage.agentStatus = '正在整理最终题目…'
        assistantMessage.content += event.content
      } else if (event.type === 'result') {
        assistantMessage.content = event.content || assistantMessage.content
        assistantMessage.questionSet = event.question_set
        assistantMessage.agentStatus = ''
      }
      await scrollToBottom()
    })
    if (!assistantMessage.content) assistantMessage.content = 'AI 没有返回可显示的内容。'
    await scrollToBottom()
  } catch (error) {
    const message = error.message || '请求 AI 服务失败，请确认后端、Redis、MySQL 和 API Key 均已配置。'
    ElMessage.error(message)
    assistantMessage.content = `请求失败：${message}`
    await scrollToBottom()
  } finally {
    isSending.value = false
  }
}

// 回车发送
const handleEnter = (event) => {
  if (event.shiftKey) return
  event.preventDefault()
  handleSend()
}

// 退出登录
const handleLogout = async () => {
  try {
    await ElMessageBox.confirm(
      '确定要退出登录吗？',
      '提示',
      {
        confirmButtonText: '确定',
        cancelButtonText: '取消',
        type: 'warning'
      }
    )

    // 删除 token
    removeToken()

    ElMessage.success('已退出登录')

    // 回到登录页
    router.push('/login')
  } catch (error) {
    // 用户点了取消，不处理
  }
}

// 上传文件占位
const handleMockUpload = () => {
  ElMessage.info('文件上传功能后续接入')
}
</script>
<style scoped>
.chat-page {
  min-height: 100vh;
  background: #f5f7fa;
  display: flex;
  flex-direction: column;
}

.chat-header {
  height: 72px;
  padding: 0 24px;
  background: #ffffff;
  border-bottom: 1px solid #ebeef5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  box-sizing: border-box;
}

.header-left h1 {
  margin: 0;
  font-size: 28px;
  color: #111827;
}

.header-left p {
  margin: 4px 0 0;
  font-size: 13px;
  color: #909399;
}

.header-right {
  display: flex;
  gap: 12px;
}

.chat-main {
  flex: 1;
  width: 100%;
  max-width: 1100px;
  margin: 0 auto;
  padding: 20px;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.message-box {
  flex: 1;
  min-height: 0;
  background: #ffffff;
  border-radius: 16px;
  padding: 20px;
  box-sizing: border-box;
  overflow-y: auto;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.06);
}

.message-row {
  display: flex;
  margin-bottom: 16px;
}

.user-row {
  justify-content: flex-end;
}

.assistant-row {
  justify-content: flex-start;
}

.message-bubble {
  max-width: 70%;
  padding: 14px 16px;
  border-radius: 14px;
  box-sizing: border-box;
  line-height: 1.7;
  word-break: break-word;
}

.user-bubble {
  background: #409eff;
  color: #ffffff;
  border-bottom-right-radius: 4px;
}

.assistant-bubble {
  background: #f2f6fc;
  color: #303133;
  border-bottom-left-radius: 4px;
}

.message-role {
  font-size: 12px;
  margin-bottom: 6px;
  opacity: 0.8;
}

.message-content {
  font-size: 14px;
  white-space: pre-wrap;
}

.question-set {
  color: #303133;
}

.question-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-bottom: 12px;
  color: #606266;
  font-size: 13px;
}

.question-card {
  margin-top: 12px;
  padding: 14px;
  border: 1px solid #d9ecff;
  border-radius: 10px;
  background: #ffffff;
}

.question-card h3 {
  margin: 0 0 8px;
  font-size: 15px;
  color: #1d4ed8;
}

.question-card p {
  margin: 8px 0;
}

.question-stem {
  font-weight: 600;
  white-space: pre-wrap;
}

.question-options {
  margin: 8px 0;
  padding-left: 20px;
}

.question-options li {
  margin: 4px 0;
}

.review-warning {
  margin: 12px 0 0;
  color: #b45309;
}

.agent-status {
  margin-bottom: 10px;
  padding: 8px 10px;
  border-left: 3px solid #409eff;
  border-radius: 4px;
  background: #ecf5ff;
  color: #606266;
  font-size: 12px;
  line-height: 1.8;
}

.agent-status-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  margin-right: 5px;
  border-radius: 50%;
  background: #409eff;
  animation: agent-working 1s ease-in-out infinite;
}

@keyframes agent-working {
  50% { opacity: 0.25; }
}

.chat-input-area {
  background: #ffffff;
  border-radius: 16px;
  padding: 16px;
  box-sizing: border-box;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.06);
}

.input-actions {
  margin-top: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.input-options {
  display: flex;
  align-items: center;
  gap: 16px;
}

.question-count-label {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #606266;
  font-size: 12px;
}

.question-count-select {
  width: 86px;
}

.tips {
  font-size: 12px;
  color: #909399;
}

@media (max-width: 768px) {
  .chat-header {
    height: auto;
    padding: 16px;
    align-items: flex-start;
    flex-direction: column;
    gap: 12px;
  }

  .header-left h1 {
    font-size: 24px;
  }

  .header-right {
    width: 100%;
  }

  .header-right .el-button {
    flex: 1;
  }

  .chat-main {
    padding: 12px;
  }

  .message-bubble {
    max-width: 85%;
  }

  .input-actions {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }

  .input-options {
    width: 100%;
    justify-content: space-between;
  }

  .tips {
    text-align: left;
  }
}
</style>
