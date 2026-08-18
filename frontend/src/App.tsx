import { useState, useEffect, useCallback, useRef } from 'react'
import {
  Inbox, Sparkles, FileText, BarChart3, Settings, RefreshCw,
  Search, ChevronDown, CheckSquare, Square, ArrowRight,
  Loader2, Send, Trash2, Eye, AlertCircle, CheckCircle2,
  Clock, Zap, Mail, Brain, TrendingUp, Bell, User,
  ArrowLeft, MessageCircle, Calendar, ListTodo, Pencil, X,
} from 'lucide-react'

// ════════════════════════════════════════════════════════════
// 类型定义
// ════════════════════════════════════════════════════════════
type Page = 'inbox' | 'email_detail' | 'process' | 'drafts' | 'stats' | 'settings' | 'search' | 'task_board'

interface EmailItem {
  id: string
  subject: string
  sender: string
  to?: string
  date: string
  body: string
  snippet: string
  is_unread: boolean
  label_ids: string[]
}

interface Classification {
  category: string
  priority: string
  needs_reply: boolean
  tags: string[]
  confidence: number
}

interface Summary {
  summary: string
  key_points: string[]
  sentiment: string
  compression_ratio: number
}

interface ActionResult {
  has_action_items: boolean
  action_items: any[]
  next_deadline: string
}

interface Draft {
  draft_id: string
  subject: string
  to: string
  cc: string
  body: string
  tone: string
  mode: string
  confidence_score: number | null
  source_email_id: string
  source_subject: string
  source_sender: string
  created_at: number
}

interface ProcessResult {
  email_id: string
  subject: string
  sender: string
  date: string
  status: string
  error: string
  classification: Classification | null
  summary: Summary | null
  actions: ActionResult | null
  draft: any
  elapsed_ms: number
}

interface TaskStatus {
  task_id: string
  status: string
  progress: number
  total: number
  processed: number
  message: string
  result: { results: ProcessResult[]; summary: any } | null
  error: string | null
}

interface TaskSourceEmail {
  id: string
  subject: string
  sender: string
  date: string
}

interface TaskCard {
  id: string
  action: string
  deadline: string | null
  priority: 'high' | 'medium' | 'low' | string
  assignee: string
  source_email: TaskSourceEmail | null
  source_text: string
  note: string
  completed: boolean
  completed_at: number | null
  created_at: number
  updated_at: number
}

interface AgentStats {
  total_calls: number
  total_tokens: number
  total_errors: number
  mode_usage: Record<string, number>
}

interface StatsData {
  classifier: AgentStats
  summarizer: AgentStats
  action_extractor: AgentStats
  drafter: AgentStats
  total_tokens: number
}

// ════════════════════════════════════════════════════════════
// API 客户端
// ════════════════════════════════════════════════════════════
const API_BASE = '/api'

async function apiRequest(path: string, options: RequestInit = {}): Promise<any> {
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    })
  } catch (e: any) {
    // 网络层错误（连不上后端 / 代理失败 / 证书问题）
    console.error('[apiRequest] 网络层失败：', path, e)
    throw new Error(
      `请求失败，请检查后端服务是否已启动（${e?.message || '未知网络错误'}）`
    )
  }

  // 响应是否成功
  if (!res.ok) {
    let msg = `HTTP ${res.status} ${res.statusText || ''}`
    try {
      const raw = await res.text()
      if (raw) {
        // 尝试当 JSON 解析，拿到业务错误信息
        try {
          const json = JSON.parse(raw)
          if (json && typeof json === 'object' && 'message' in json) {
            msg += `：${json.message}`
          }
        } catch {
          // 不是 JSON，当作纯文本截取
          msg += `：${raw.slice(0, 300)}`
        }
      }
    } catch {
      // text() 也失败，忽略
    }
    console.error('[apiRequest] HTTP 错误：', path, msg)
    throw new Error(msg)
  }

  // OK 但 body 为空（典型现象：后端进程崩了但连接半开 / Vite 代理返回空）
  const text = await res.text()
  if (!text || !text.trim()) {
    console.error('[apiRequest] 空响应体：', path, 'status=', res.status)
    throw new Error(
      '后端返回了空响应，请确认 8000 端口的 FastAPI 服务是否在正常运行（重启一下通常可解决）'
    )
  }

  let data: any
  try {
    data = JSON.parse(text)
  } catch (e: any) {
    console.error('[apiRequest] JSON 解析失败：', path, 'body[:200]=', text.slice(0, 200))
    throw new Error(
      `后端返回了非 JSON 内容（${e?.message || '解析失败'}）：` +
      `${text.slice(0, 80)}${text.length > 80 ? '…' : ''}`
    )
  }
  if (data.code !== 0) throw new Error(data.message || '请求失败')
  return data.data
}

const api = {
  health: () => apiRequest('/health'),
  listEmails: (params: Record<string, any> = {}) => {
    const q = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => { if (v) q.set(k, String(v)) })
    return apiRequest(`/emails?${q}`)
  },
  getEmail: (id: string) => apiRequest(`/emails/${id}`),
  processOne: (email: any) => apiRequest('/emails/process-one', { method: 'POST', body: JSON.stringify(email) }),
  processBatch: (params: any) => apiRequest('/emails/process', { method: 'POST', body: JSON.stringify(params) }),
  processSelected: (emails: any[]) => apiRequest('/emails/process-selected', { method: 'POST', body: JSON.stringify({ emails }) }),
  taskStatus: (taskId: string) => apiRequest(`/emails/process/${taskId}/status`),
  sendEmail: (payload: any) => apiRequest('/emails/send', { method: 'POST', body: JSON.stringify(payload) }),
  markAsRead: (id: string) => apiRequest(`/emails/${id}/mark-read`, { method: 'POST' }),
  getStats: () => apiRequest('/stats'),
  resetStats: () => apiRequest('/stats/reset', { method: 'POST' }),
  listDrafts: () => apiRequest('/drafts'),
  deleteDraft: (id: string) => apiRequest(`/drafts/${id}`, { method: 'DELETE' }),
  sendDraft: (id: string, dryRun = false) => apiRequest(`/drafts/${id}/send?dry_run=${dryRun}`, { method: 'POST' }),
  updateDraft: (id: string, patch: Partial<{ subject: string; to: string; cc: string; body: string; tone: string }>) =>
    apiRequest(`/drafts/${id}`, { method: 'PUT', body: JSON.stringify(patch) }),
  searchEmails: (query: string) => apiRequest('/emails/search', { method: 'POST', body: JSON.stringify({ query }) }),
  // 任务看板
  listTasks: (): Promise<{ tasks: TaskCard[] }> => apiRequest('/tasks'),
  createTask: (payload: Partial<TaskCard> & { action: string }) => apiRequest('/tasks', { method: 'POST', body: JSON.stringify(payload) }),
  updateTask: (id: string, patch: { completed?: boolean; note?: string }) => apiRequest(`/tasks/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  deleteTask: (id: string) => apiRequest(`/tasks/${id}`, { method: 'DELETE' }),
}

// ════════════════════════════════════════════════════════════
// 工具函数
// ════════════════════════════════════════════════════════════
function cn(...classes: (string | false | undefined)[]) {
  return classes.filter(Boolean).join(' ')
}

function formatTime(dateStr: string): string {
  if (!dateStr) return ''
  const d = new Date(dateStr)
  if (isNaN(d.getTime())) return dateStr
  const now = new Date()
  const diff = now.getTime() - d.getTime()
  if (diff < 60000) return '刚刚'
  if (diff < 3600000) return `${Math.floor(diff / 60000)}分钟前`
  if (diff < 86400000) return `${Math.floor(diff / 3600000)}小时前`
  return `${d.getMonth() + 1}月${d.getDate()}日`
}

function categoryColor(cat: string): string {
  const map: Record<string, string> = {
    work: 'bg-blue-50 text-blue-700 border-blue-200',
    urgent: 'bg-red-50 text-red-700 border-red-200',
    notification: 'bg-gray-50 text-gray-600 border-gray-200',
    personal: 'bg-green-50 text-green-700 border-green-200',
    spam: 'bg-yellow-50 text-yellow-700 border-yellow-200',
    unknown: 'bg-gray-50 text-gray-500 border-gray-200',
  }
  return map[cat] || map.unknown
}

function modeColor(mode: string): string {
  const map: Record<string, string> = {
    simple: 'bg-blue-50 text-blue-700 border-blue-200',
    tool: 'bg-purple-50 text-purple-700 border-purple-200',
    'auto-skip': 'bg-gray-50 text-gray-500 border-gray-200',
  }
  return map[mode] || 'bg-gray-50 text-gray-500 border-gray-200'
}

function priorityColor(p: string): string {
  if (p === 'high') return 'bg-red-50 text-red-700 border-red-200'
  if (p === 'medium') return 'bg-yellow-50 text-yellow-700 border-yellow-200'
  return 'bg-gray-50 text-gray-500 border-gray-200'
}

// ════════════════════════════════════════════════════════════
// 侧边导航栏
// ════════════════════════════════════════════════════════════
const NAV_ITEMS: { key: Page; label: string; icon: any }[] = [
  { key: 'inbox', label: '收件箱', icon: Inbox },
  { key: 'search', label: '对话搜索', icon: MessageCircle },
  { key: 'process', label: '智能处理', icon: Sparkles },
  { key: 'task_board', label: '任务看板', icon: ListTodo },
  { key: 'drafts', label: '草稿箱', icon: FileText },
  { key: 'stats', label: '统计中心', icon: BarChart3 },
  { key: 'settings', label: '设置', icon: Settings },
]

function Sidebar({ active, onChange }: { active: Page; onChange: (p: Page) => void }) {
  return (
    <aside className="w-60 bg-white border-r border-gray-200 flex flex-col h-screen sticky top-0">
      {/* Logo */}
      <div className="h-16 flex items-center gap-2.5 px-6 border-b border-gray-100">
        <div className="w-8 h-8 rounded-lg bg-brand-600 flex items-center justify-center">
          <Mail className="w-4.5 h-4.5 text-white" size={18} />
        </div>
        <span className="font-bold text-[15px] text-gray-900">Smart Email Agent</span>
      </div>

      {/* Nav */}
      <nav className="flex-1 py-4 px-3">
        {NAV_ITEMS.map(item => {
          const Icon = item.icon
          const isActive = active === item.key
          return (
            <button
              key={item.key}
              onClick={() => onChange(item.key)}
              className={cn(
                'w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-all duration-150 mb-0.5',
                isActive
                  ? 'bg-brand-50 text-brand-700'
                  : 'text-gray-600 hover:bg-gray-50 hover:text-gray-900'
              )}
            >
              <Icon size={18} className={isActive ? 'text-brand-600' : 'text-gray-400'} />
              {item.label}
            </button>
          )
        })}
      </nav>

      {/* 底部用户区 */}
      <div className="p-3 border-t border-gray-100">
        <div className="flex items-center gap-3 px-3 py-2 rounded-lg hover:bg-gray-50 cursor-pointer transition-colors">
          <div className="w-8 h-8 rounded-full bg-gradient-to-br from-brand-400 to-brand-600 flex items-center justify-center text-white text-sm font-medium">
            L
          </div>
          <div className="flex-1 min-w-0">
            <div className="text-sm font-medium text-gray-900 truncate">用户</div>
            <div className="text-xs text-gray-400 truncate">在线</div>
          </div>
          <Settings size={16} className="text-gray-400" />
        </div>
      </div>
    </aside>
  )
}

// ════════════════════════════════════════════════════════════
// 顶部工具栏
// ════════════════════════════════════════════════════════════
function TopBar({ title, actions }: { title: string; actions?: React.ReactNode }) {
  return (
    <header className="h-16 bg-white border-b border-gray-200 flex items-center justify-between px-8 sticky top-0 z-10">
      <h1 className="text-lg font-semibold text-gray-900">{title}</h1>
      <div className="flex items-center gap-2">{actions}</div>
    </header>
  )
}

// ════════════════════════════════════════════════════════════
// Badge 组件
// ════════════════════════════════════════════════════════════
function Badge({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium border', className)}>
      {children}
    </span>
  )
}

// ════════════════════════════════════════════════════════════
// 收件箱页面
// ════════════════════════════════════════════════════════════
function InboxPage({ onNavigateProcess, onSetTaskId, onNavigateDetail, processVersion }: { onNavigateProcess?: () => void; onSetTaskId?: (id: string) => void; onNavigateDetail?: (email: EmailItem) => void; processVersion?: number }) {
  const [emails, setEmails] = useState<EmailItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [detail, setDetail] = useState<EmailItem | null>(null)
  const [processResult, setProcessResult] = useState<ProcessResult | null>(null)
  const [processing, setProcessing] = useState(false)
  const [maxResults, setMaxResults] = useState(10)
  const [query, setQuery] = useState('')
  const [batchTaskId, setBatchTaskId] = useState('')
  const [batchPolling, setBatchPolling] = useState(false)
  const [batchProgress, setBatchProgress] = useState<TaskStatus | null>(null)
  const [showDetailPanel, setShowDetailPanel] = useState(false)
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // 已处理的邮件 id 集合（用于在卡片上标记处理状态）
  const [processedIds, setProcessedIds] = useState<Set<string>>(new Set())

  const loadEmails = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const data = await api.listEmails({ max_results: maxResults, label_name: 'INBOX', query: query || undefined })
      setEmails(data.emails || [])
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [maxResults, query])

  useEffect(() => { loadEmails() }, [loadEmails])
  // keep-alive 模式：有新的处理完成时自动刷新邮件列表
  useEffect(() => {
    if (processVersion === undefined || processVersion === 0) return
    loadEmails()
    setBatchProgress(null)
    setProcessResult(null)
    // 注意：不清空 processedIds — 已处理标记应持久保留
  }, [processVersion])
  useEffect(() => () => { if (pollRef.current) clearTimeout(pollRef.current) }, [])

  const toggleSelect = (id: string) => {
    const next = new Set(selected)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    setSelected(next)
  }

  const selectAll = () => {
    if (selected.size === emails.length) setSelected(new Set())
    else setSelected(new Set(emails.map(e => e.id)))
  }

  const openDetail = async (email: EmailItem) => {
    console.log('[InboxPage] openDetail 被调用，email.id=', email.id, 'subject=', email.subject)
    setDetail(email)
    setProcessResult(null)
    setShowDetailPanel(true)
    // 如果未读，标记为已读
    if (email.is_unread) {
      api.markAsRead(email.id).then(() => {
        setEmails(prev => prev.map(e => e.id === email.id ? { ...e, is_unread: false } : e))
        setDetail(prev => prev ? { ...prev, is_unread: false } : null)
      }).catch(() => { })
    }
    // 重新拉取单封邮件详情（列表可能没带完整正文）
    try {
      const full = await api.getEmail(email.id)
      if (full && full.email) {
        const body = full.email.body || full.email.snippet || email.body || email.snippet || ''
        setDetail(prev => prev ? { ...prev, body, snippet: full.email.snippet || prev.snippet } : null)
      }
    } catch (_) {
      // 拉取失败就用列表里的内容
    }
  }

  const processOne = async () => {
    if (!detail) return
    setProcessing(true)
    setProcessResult(null)
    try {
      const result = await api.processOne({
        subject: detail.subject,
        from: detail.sender,
        body: detail.body || detail.snippet || '',
        snippet: detail.snippet,
        date: detail.date,
      })
      setProcessResult(result)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setProcessing(false)
    }
  }

  // 批量处理选中的邮件
  const batchProcess = async () => {
    const selectedEmails = emails.filter(e => selected.has(e.id))
    if (selectedEmails.length === 0) return
    setBatchPolling(true)
    setBatchProgress(null)
    setError('')
    try {
      const payload = selectedEmails.map(e => ({
        subject: e.subject,
        from: e.sender,
        body: e.body || e.snippet || '',
        snippet: e.snippet,
        date: e.date,
      }))
      const data = await api.processSelected(payload)
      setBatchTaskId(data.task_id)
      onSetTaskId?.(data.task_id)
      // 记录本轮选中的邮件 ID，处理完成后标记为已处理
      const selectedIds = new Set(selectedEmails.map(e => e.id))
      pollBatch(data.task_id, selectedIds)
    } catch (e: any) {
      setError(e.message)
      setBatchPolling(false)
    }
  }

  const pollBatch = async (taskId: string, selectedIds?: Set<string>) => {
    try {
      const status = await api.taskStatus(taskId)
      setBatchProgress(status)
      if (status.status === 'completed' || status.status === 'failed') {
        setBatchPolling(false)
        // 把选中的邮件 id 加入 processedIds，用于卡片标记
        if (selectedIds && selectedIds.size > 0) {
          setProcessedIds(prev => {
            const next = new Set(prev)
            selectedIds.forEach(id => next.add(id))
            return next
          })
        }
        return
      }
      pollRef.current = setTimeout(() => pollBatch(taskId, selectedIds), 1500)
    } catch (e: any) {
      setError(e.message)
      setBatchPolling(false)
    }
  }

  // 标记选中邮件为已读
  const markSelectedRead = async () => {
    const ids = Array.from(selected)
    for (const id of ids) {
      try { await api.markAsRead(id) } catch { }
    }
    setEmails(prev => prev.map(e => selected.has(e.id) ? { ...e, is_unread: false } : e))
    setSelected(new Set())
  }

  const unreadCount = emails.filter(e => e.is_unread).length

  return (
    <div className="flex h-[calc(100vh-4rem)]">
      {/* 邮件列表 */}
      <div className="flex-1 min-w-0 flex flex-col overflow-hidden">
        {/* 工具栏 */}
        <div className="px-8 py-3 flex items-center gap-3 border-b border-gray-100 bg-gray-50/50">
          <button onClick={selectAll} className="flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-700 transition-colors">
            {selected.size === emails.length && emails.length > 0
              ? <CheckSquare size={16} className="text-brand-600" />
              : <Square size={16} />}
            全选
          </button>
          {selected.size > 0 && (
            <span className="text-sm text-brand-600 font-medium">已选 {selected.size} 封</span>
          )}
          {unreadCount > 0 && selected.size === 0 && (
            <span className="text-sm text-gray-400">{unreadCount} 封未读</span>
          )}
          <div className="flex-1" />
          <input
            value={query}
            onChange={e => setQuery(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && loadEmails()}
            placeholder="搜索邮件..."
            className="w-56 px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-brand-400 focus:ring-1 focus:ring-brand-100"
          />
          <select
            value={maxResults}
            onChange={e => setMaxResults(Number(e.target.value))}
            className="px-2 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-brand-400"
          >
            <option value={5}>5 封</option>
            <option value={10}>10 封</option>
            <option value={20}>20 封</option>
          </select>
          <button
            onClick={loadEmails}
            disabled={loading}
            className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-white bg-brand-600 rounded-lg hover:bg-brand-700 transition-colors disabled:opacity-50"
          >
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            刷新
          </button>
        </div>

        {/* 批量操作栏 */}
        {selected.size > 0 && (
          <div className="px-8 py-2.5 flex items-center gap-3 border-b border-gray-100 bg-brand-50/50 animate-fade-in">
            <button
              onClick={batchProcess}
              disabled={batchPolling}
              className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-white bg-brand-600 rounded-lg hover:bg-brand-700 transition-colors disabled:opacity-50"
            >
              {batchPolling ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />}
              {batchPolling ? '处理中...' : `AI 处理 ${selected.size} 封`}
            </button>
            <button
              onClick={markSelectedRead}
              className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-gray-600 border border-gray-200 rounded-lg hover:bg-white transition-colors"
            >
              <CheckCircle2 size={14} /> 标记已读
            </button>
            <button
              onClick={() => setSelected(new Set())}
              className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-gray-500 hover:text-gray-700 transition-colors"
            >
              取消选择
            </button>
            {batchPolling && batchProgress && (
              <div className="flex-1 flex items-center gap-2 ml-4">
                <div className="flex-1 h-1.5 bg-gray-200 rounded-full overflow-hidden max-w-xs">
                  <div className="h-full bg-brand-600 rounded-full transition-all duration-500" style={{ width: `${batchProgress.progress}%` }} />
                </div>
                <span className="text-xs text-gray-500">{batchProgress.processed}/{batchProgress.total}</span>
              </div>
            )}
          </div>
        )}

        {/* 批量处理结果提示 */}
        {batchProgress?.status === 'completed' && (
          <div className="mx-8 mt-3 p-3 bg-green-50 border border-green-200 rounded-lg text-sm text-green-700 flex items-center gap-2">
            <CheckCircle2 size={16} />
            批量处理完成：{batchProgress.result?.summary.successful} 成功，{batchProgress.result?.summary.drafted} 生成草稿，{batchProgress.result?.summary.skipped} 跳过
            {onNavigateProcess && (
              <button onClick={onNavigateProcess} className="ml-auto text-brand-600 font-medium hover:underline">
                查看详情 →
              </button>
            )}
          </div>
        )}

        {/* 邮件列表 */}
        <div className="flex-1 overflow-y-auto">
          {error && (
            <div className="mx-8 mt-4 p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-600 flex items-center gap-2">
              <AlertCircle size={16} /> {error}
            </div>
          )}
          {loading && emails.length === 0 ? (
            <div className="flex items-center justify-center py-20 text-gray-400">
              <Loader2 className="animate-spin mr-2" size={20} /> 加载中...
            </div>
          ) : emails.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-20 text-gray-400">
              <Inbox size={40} className="mb-3 opacity-40" />
              <p className="text-sm">暂无邮件，点击刷新从 Gmail 加载</p>
            </div>
          ) : (
            emails.map(email => (
              <div
                key={email.id}
                onClick={() => openDetail(email)}
                className={cn(
                  'flex items-center gap-3 px-8 py-3.5 border-b border-gray-50 cursor-pointer transition-colors',
                  detail?.id === email.id ? 'bg-brand-50/60' : 'hover:bg-gray-50'
                )}
              >
                <button
                  onClick={e => { e.stopPropagation(); toggleSelect(email.id) }}
                  className="flex-shrink-0"
                >
                  {selected.has(email.id)
                    ? <CheckSquare size={16} className="text-brand-600" />
                    : <Square size={16} className="text-gray-300" />}
                </button>
                {/* 未读蓝点 */}
                <div className="w-2 flex-shrink-0">
                  {email.is_unread && <div className="w-2 h-2 rounded-full bg-brand-500" />}
                </div>
                <div className={cn('w-40 flex-shrink-0 text-sm truncate', email.is_unread ? 'font-semibold text-gray-900' : 'text-gray-600')}>
                  {email.sender}
                </div>
                <div className="flex-1 min-w-0">
                  <div className={cn('text-sm truncate', email.is_unread ? 'font-semibold text-gray-900' : 'font-medium text-gray-700')}>
                    {email.subject}
                  </div>
                  <div className="text-xs text-gray-400 truncate">{email.snippet}</div>
                </div>
                {email.is_unread && (
                  <span className="badge bg-blue-50 text-blue-700 border border-blue-200 px-1.5 py-0.5 rounded text-xs font-medium flex-shrink-0">未读</span>
                )}
                {processedIds.has(email.id) && (
                  <span className="badge bg-green-50 text-green-700 border border-green-200 px-1.5 py-0.5 rounded text-xs font-medium flex-shrink-0">
                    已处理
                  </span>
                )}
                <div className="text-xs text-gray-400 flex-shrink-0">{formatTime(email.date)}</div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* 详情面板 */}
      {detail && showDetailPanel && (
        <div className="w-[480px] flex-shrink-0 border-l border-gray-200 flex flex-col bg-white overflow-hidden">
          {/* 顶部：主题 + 发件人信息 + 操作按钮 */}
          <div className="p-5 border-b border-gray-100 flex-shrink-0">
            <div className="flex items-start justify-between mb-3 gap-3">
              <h2 className="text-base font-semibold text-gray-900 leading-snug break-words flex-1">{detail.subject}</h2>
              <button
                onClick={() => setShowDetailPanel(false)}
                className="text-gray-400 hover:text-gray-600 p-1 -mt-1 -mr-1 flex-shrink-0"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
              </button>
            </div>
            <div className="flex items-center gap-2 text-sm text-gray-600 mb-1">
              <User size={14} className="text-gray-400" />
              <span className="truncate" title={detail.sender}>{detail.sender}</span>
            </div>
            <div className="flex items-center gap-2 text-xs text-gray-400">
              <Clock size={12} /> {detail.date}
            </div>
          </div>

          {/* 正文预览区域 */}
          <div className="p-5 border-b border-gray-100 flex-1 min-h-[120px] overflow-y-auto">
            <div className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">邮件正文</div>
            {detail.body || detail.snippet ? (
              <div className="text-sm text-gray-700 whitespace-pre-wrap leading-7 bg-gray-50 rounded-lg p-4 border border-gray-100">
                {detail.body || detail.snippet}
              </div>
            ) : (
              <div className="text-sm text-gray-400 italic flex items-center gap-2 py-6 justify-center bg-gray-50 rounded-lg border border-dashed border-gray-200">
                <AlertCircle size={18} />
                该邮件无正文内容
              </div>
            )}
            {/* 查看完整原文按钮（始终显示，跳转到整页详情，与对话搜索一致） */}
            {onNavigateDetail && (
              <button
                onClick={() => onNavigateDetail(detail)}
                className="mt-3 w-full flex items-center justify-center gap-2 px-4 py-2 text-sm font-medium text-brand-700 bg-brand-50 rounded-lg hover:bg-brand-100 transition-colors border border-brand-200"
              >
                <Eye size={16} />
                查看完整原文
              </button>
            )}
          </div>

          {/* AI 处理按钮 */}
          <div className="p-5 border-b border-gray-100 flex-shrink-0">
            <button
              onClick={processOne}
              disabled={processing}
              className="w-full flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-medium text-white bg-brand-600 rounded-lg hover:bg-brand-700 transition-colors disabled:opacity-50 shadow-sm"
            >
              {processing ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />}
              {processing ? 'AI 处理中...' : 'AI 处理这封邮件'}
            </button>
          </div>

          {/* 处理结果 */}
          {processResult && (
            <div className="p-5 space-y-4 overflow-y-auto flex-shrink-0 max-h-[400px]">
              <div className="text-xs font-semibold text-gray-400 uppercase tracking-wide">AI 分析结果</div>

              {processResult.classification && (
                <div>
                  <div className="text-xs text-gray-500 mb-2">分类</div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge className={categoryColor(processResult.classification.category)}>
                      {processResult.classification.category}
                    </Badge>
                    <Badge className={priorityColor(processResult.classification.priority)}>
                      {processResult.classification.priority}
                    </Badge>
                    <Badge className={processResult.classification.needs_reply ? 'bg-blue-50 text-blue-700 border-blue-200' : 'bg-gray-50 text-gray-500 border-gray-200'}>
                      {processResult.classification.needs_reply ? '需回复' : '无需回复'}
                    </Badge>
                  </div>
                </div>
              )}

              {processResult.summary && (
                <div>
                  <div className="text-xs text-gray-500 mb-2">摘要</div>
                  <p className="text-sm text-gray-700 leading-relaxed bg-gray-50 rounded-lg p-3 border border-gray-100">
                    {processResult.summary.summary}
                  </p>
                  <div className="flex gap-1.5 mt-2">
                    <Badge className="bg-gray-50 text-gray-500 border-gray-200">
                      压缩率 {(processResult.summary.compression_ratio * 100).toFixed(1)}%
                    </Badge>
                    <Badge className="bg-gray-50 text-gray-500 border-gray-200">
                      {processResult.summary.sentiment}
                    </Badge>
                  </div>
                </div>
              )}

              {processResult.actions && (
                <div>
                  <div className="text-xs text-gray-500 mb-2">行动项</div>
                  {processResult.actions.has_action_items ? (
                    processResult.actions.action_items.map((item, i) => (
                      <div key={i} className="text-sm text-gray-700 flex items-start gap-2 mb-1.5">
                        <ArrowRight size={14} className="text-brand-500 mt-0.5 flex-shrink-0" />
                        <span>{typeof item === 'string' ? item : item.task}</span>
                      </div>
                    ))
                  ) : (
                    <span className="text-sm text-gray-400">无待办事项</span>
                  )}
                </div>
              )}

              {processResult.draft && (
                <div>
                  <div className="text-xs text-gray-500 mb-2">草稿</div>
                  <div className="flex gap-1.5 mb-2">
                    <Badge className={modeColor(processResult.draft._meta?.mode)}>
                      {processResult.draft._meta?.mode}
                    </Badge>
                    {processResult.draft._meta?.confidence_score !== undefined && (
                      <Badge className="bg-gray-50 text-gray-500 border-gray-200">
                        置信度 {processResult.draft._meta.confidence_score}
                      </Badge>
                    )}
                  </div>
                  {!processResult.draft.skipped ? (
                    <div className="p-3 bg-brand-50 rounded-lg text-sm text-gray-700 whitespace-pre-wrap max-h-48 overflow-y-auto border border-brand-100">
                      {processResult.draft.body}
                    </div>
                  ) : (
                    <span className="text-sm text-gray-400">{processResult.draft.body}</span>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 智能处理页面
// ════════════════════════════════════════════════════════════
function ProcessPage({ initialTaskId, onProcessingComplete }: { initialTaskId?: string; onProcessingComplete?: () => void }) {
  const [maxResults, setMaxResults] = useState(5)
  const [creating, setCreating] = useState(false)
  const [taskStatus, setTaskStatus] = useState<TaskStatus | null>(null)
  const [polling, setPolling] = useState(false)
  const [error, setError] = useState('')
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const activeTaskIdRef = useRef<string>('')
  const notifSentRef = useRef(false)

  const pollTask = async (taskId: string) => {
    // 防止旧任务继续轮询覆盖新任务
    if (activeTaskIdRef.current !== taskId) return
    try {
      const status = await api.taskStatus(taskId)
      setTaskStatus(status)
      if (status.status === 'completed' || status.status === 'failed') {
        setPolling(false)
        // 通知其他页面（收件箱、任务看板、草稿箱）有新处理完成
        if (!notifSentRef.current) {
          notifSentRef.current = true
          onProcessingComplete?.()
        }
        return
      }
      pollRef.current = setTimeout(() => pollTask(taskId), 1500)
    } catch (e: any) {
      setError(e.message)
      setPolling(false)
    }
  }

  const startBatch = async () => {
    setCreating(true)
    setError('')
    setTaskStatus(null)
    notifSentRef.current = false
    try {
      const data = await api.processBatch({ max_results: maxResults, label_name: 'INBOX' })
      activeTaskIdRef.current = data.task_id
      setPolling(true)
      pollTask(data.task_id)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setCreating(false)
    }
  }

  // 从收件箱跳转过来时，自动轮询传入的 taskId（每次 initialTaskId 变化都重置）
  useEffect(() => {
    if (!initialTaskId) return
    // 清掉之前的轮询
    if (pollRef.current) {
      clearTimeout(pollRef.current)
      pollRef.current = null
    }
    // 重置状态并开始新任务轮询
    notifSentRef.current = false
    activeTaskIdRef.current = initialTaskId
    setTaskStatus(null)
    setError('')
    setPolling(true)
    pollTask(initialTaskId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialTaskId])

  useEffect(() => () => { if (pollRef.current) clearTimeout(pollRef.current) }, [])

  const summary = taskStatus?.result?.summary

  return (
    <div className="p-8 max-w-5xl">
      {/* 配置卡片 */}
      <div className="bg-white rounded-xl border border-gray-200 p-6 mb-6">
        <div className="flex items-center gap-3 mb-4">
          <div className="w-10 h-10 rounded-lg bg-brand-50 flex items-center justify-center">
            <Brain className="text-brand-600" size={20} />
          </div>
          <div>
            <h2 className="text-base font-semibold text-gray-900">批量智能处理</h2>
            <p className="text-sm text-gray-500">从 Gmail 读取邮件，自动完成 分类 → 摘要 → 行动项 → 起草</p>
          </div>
        </div>

        <div className="flex items-end gap-4">
          <div>
            <label className="block text-xs font-medium text-gray-500 mb-1.5">处理数量</label>
            <select
              value={maxResults}
              onChange={e => setMaxResults(Number(e.target.value))}
              className="px-3 py-2 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-brand-400 focus:ring-1 focus:ring-brand-100"
            >
              <option value={3}>3 封</option>
              <option value={5}>5 封</option>
              <option value={10}>10 封</option>
              <option value={20}>20 封</option>
            </select>
          </div>
          <button
            onClick={startBatch}
            disabled={creating || polling}
            className="flex items-center gap-2 px-5 py-2 text-sm font-medium text-white bg-brand-600 rounded-lg hover:bg-brand-700 transition-colors disabled:opacity-50"
          >
            {creating || polling ? <Loader2 size={16} className="animate-spin" /> : <Zap size={16} />}
            {creating ? '创建任务...' : polling ? '处理中...' : '开始处理'}
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-600 flex items-center gap-2 mb-6">
          <AlertCircle size={16} /> {error}
        </div>
      )}

      {/* 进度卡片 */}
      {taskStatus && (
        <div className="bg-white rounded-xl border border-gray-200 p-6 mb-6">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-gray-900">任务进度</span>
              <Badge className={
                taskStatus.status === 'completed' ? 'bg-green-50 text-green-700 border-green-200'
                  : taskStatus.status === 'failed' ? 'bg-red-50 text-red-700 border-red-200'
                    : 'bg-yellow-50 text-yellow-700 border-yellow-200'
              }>
                {taskStatus.status === 'completed' ? '已完成' : taskStatus.status === 'failed' ? '失败' : '处理中'}
              </Badge>
            </div>
            <span className="text-xs text-gray-400 font-mono">{taskStatus.task_id}</span>
          </div>

          {/* 进度条 */}
          <div className="w-full h-2 bg-gray-100 rounded-full overflow-hidden mb-2">
            <div
              className="h-full bg-brand-600 rounded-full transition-all duration-500"
              style={{ width: `${taskStatus.progress}%` }}
            />
          </div>
          <div className="flex items-center justify-between text-xs text-gray-500">
            <span>{taskStatus.message}</span>
            <span>{taskStatus.processed}/{taskStatus.total}</span>
          </div>
        </div>
      )}

      {/* 汇总统计 */}
      {summary && (
        <div className="grid grid-cols-6 gap-4 mb-6">
          {[
            { label: '总计', value: summary.total, icon: Mail, color: 'text-gray-900' },
            { label: '成功', value: summary.successful, icon: CheckCircle2, color: 'text-green-600' },
            { label: '失败', value: summary.failed, icon: AlertCircle, color: 'text-red-600' },
            { label: '已起草', value: summary.drafted, icon: FileText, color: 'text-brand-600' },
            { label: '已跳过', value: summary.skipped, icon: ChevronDown, color: 'text-gray-500' },
            { label: '平均耗时', value: `${summary.avg_time_ms}ms`, icon: Clock, color: 'text-gray-900' },
          ].map((stat, i) => {
            const Icon = stat.icon
            return (
              <div key={i} className="bg-white rounded-xl border border-gray-200 p-4">
                <Icon size={16} className="text-gray-400 mb-2" />
                <div className={cn('text-xl font-bold', stat.color)}>{stat.value}</div>
                <div className="text-xs text-gray-400 mt-0.5">{stat.label}</div>
              </div>
            )
          })}
        </div>
      )}

      {/* 每封邮件结果 */}
      {taskStatus?.result?.results && (
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-gray-700">处理详情</h3>
          {taskStatus.result.results.map((r, i) => (
            <div key={i} className="bg-white rounded-xl border border-gray-200 p-5">
              <div className="flex items-start justify-between mb-2">
                <div className="flex-1 min-w-0">
                  <div className="text-sm font-medium text-gray-900 truncate">{r.subject}</div>
                  <div className="text-xs text-gray-400 mt-0.5">{r.sender} | {formatTime(r.date)} | {r.elapsed_ms}ms</div>
                </div>
                <Badge className={r.status === 'ok' ? 'bg-green-50 text-green-700 border-green-200' : 'bg-red-50 text-red-700 border-red-200'}>
                  {r.status === 'ok' ? '成功' : '失败'}
                </Badge>
              </div>

              {r.error && <div className="text-sm text-red-500 mt-2">{r.error}</div>}

              {r.classification && (
                <div className="flex flex-wrap gap-1.5 mt-3">
                  <Badge className={categoryColor(r.classification.category)}>{r.classification.category}</Badge>
                  <Badge className={priorityColor(r.classification.priority)}>{r.classification.priority}</Badge>
                  <Badge className={r.classification.needs_reply ? 'bg-blue-50 text-blue-700 border-blue-200' : 'bg-gray-50 text-gray-500 border-gray-200'}>
                    {r.classification.needs_reply ? '需回复' : '无需回复'}
                  </Badge>
                </div>
              )}

              {r.summary && (
                <p className="text-sm text-gray-600 mt-2 leading-relaxed">{r.summary.summary}</p>
              )}

              {r.draft && (
                <div className="flex gap-1.5 mt-2">
                  <Badge className={modeColor(r.draft._meta?.mode)}>{r.draft._meta?.mode}</Badge>
                  {r.draft._meta?.confidence_score !== undefined && (
                    <Badge className="bg-gray-50 text-gray-500 border-gray-200">置信度 {r.draft._meta.confidence_score}</Badge>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 草稿箱页面
// ════════════════════════════════════════════════════════════
function DraftsPage({ visible }: { visible: boolean }) {
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState<string | null>(null)
  const [sending, setSending] = useState('')
  // 编辑相关状态
  const [editing, setEditing] = useState<string | null>(null)
  const [editForm, setEditForm] = useState<{ subject: string; to: string; cc: string; body: string }>({
    subject: '', to: '', cc: '', body: '',
  })
  const [saving, setSaving] = useState('')
  const [toastMsg, setToastMsg] = useState<string | null>(null)

  const showToast = (m: string) => {
    setToastMsg(m)
    setTimeout(() => setToastMsg(null), 1800)
  }

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const data = await api.listDrafts()
      setDrafts(data.drafts || [])
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])

  // keep-alive 模式：首次挂载和切回页面时自动刷新（visible 从 false→true 触发）
  useEffect(() => { if (visible) load() }, [visible, load])

  const remove = async (id: string) => {
    if (!confirm('确定删除这个草稿？')) return
    try {
      await api.deleteDraft(id)
      setDrafts(prev => prev.filter(d => d.draft_id !== id))
    } catch (e: any) {
      setError(e.message)
    }
  }

  const send = async (id: string) => {
    if (!confirm('确定发送这封邮件？此操作不可撤销。')) return
    setSending(id)
    try {
      await api.sendDraft(id, false)
      setDrafts(prev => prev.filter(d => d.draft_id !== id))
      showToast('发送成功！')
    } catch (e: any) {
      setError(e.message)
    } finally {
      setSending('')
    }
  }

  // 进入编辑模式
  const startEdit = (draft: Draft) => {
    setEditing(draft.draft_id)
    setExpanded(null) // 关闭查看模式
    setEditForm({
      subject: draft.subject,
      to: draft.to,
      cc: draft.cc || '',
      body: draft.body || '',
    })
  }

  const cancelEdit = () => {
    setEditing(null)
  }

  const saveEdit = async (id: string) => {
    setSaving(id)
    try {
      const updated = await api.updateDraft(id, editForm)
      setDrafts(prev => prev.map(d => d.draft_id === id ? { ...d, ...editForm, updated_at: Date.now() / 1000 } : d))
      setEditing(null)
      showToast('草稿已保存')
    } catch (e: any) {
      setError(e.message)
    } finally {
      setSaving('')
    }
  }

  return (
    <div className="p-8 max-w-4xl">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h2 className="text-lg font-semibold text-gray-900">草稿箱</h2>
          <p className="text-sm text-gray-500 mt-0.5">AI 生成的邮件草稿，确认后可一键发送</p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium text-gray-600 border border-gray-200 rounded-lg hover:bg-gray-50 transition-colors"
        >
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> 刷新
        </button>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-600 flex items-center gap-2 mb-4">
          <AlertCircle size={16} /> {error}
        </div>
      )}

      {toastMsg && (
        <div className="fixed bottom-6 right-6 z-50 px-4 py-2 bg-gray-900 text-white text-sm rounded-lg shadow-lg">
          {toastMsg}
        </div>
      )}

      {drafts.length === 0 && !loading ? (
        <div className="flex flex-col items-center justify-center py-20 text-gray-400">
          <FileText size={40} className="mb-3 opacity-40" />
          <p className="text-sm">草稿箱为空</p>
        </div>
      ) : (
        <div className="space-y-3">
          {drafts.map(draft => {
            const isEditing = editing === draft.draft_id
            return (
              <div key={draft.draft_id} className="bg-white rounded-xl border border-gray-200 p-5">
                <div className="flex items-start justify-between mb-2">
                  <div className="flex-1 min-w-0">
                    <div className="text-sm font-medium text-gray-900">
                      {isEditing ? '编辑草稿' : draft.subject}
                    </div>
                    {!isEditing && (
                      <div className="text-xs text-gray-400 mt-0.5">
                        收件人: {draft.to} | 来源: {draft.source_subject}
                      </div>
                    )}
                  </div>
                  <div className="flex gap-1.5">
                    <Badge className={modeColor(draft.mode)}>{draft.mode}</Badge>
                    {draft.confidence_score !== null && draft.confidence_score !== undefined && (
                      <Badge className="bg-gray-50 text-gray-500 border-gray-200">{draft.confidence_score}</Badge>
                    )}
                  </div>
                </div>

                {/* 编辑模式 */}
                {isEditing ? (
                  <div className="mt-3 space-y-2">
                    <div>
                      <label className="block text-xs text-gray-500 mb-1">主题</label>
                      <input
                        type="text"
                        value={editForm.subject}
                        onChange={e => setEditForm(f => ({ ...f, subject: e.target.value }))}
                        className="w-full px-2.5 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-400"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-xs text-gray-500 mb-1">收件人</label>
                        <input
                          type="text"
                          value={editForm.to}
                          onChange={e => setEditForm(f => ({ ...f, to: e.target.value }))}
                          className="w-full px-2.5 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-400"
                        />
                      </div>
                      <div>
                        <label className="block text-xs text-gray-500 mb-1">抄送</label>
                        <input
                          type="text"
                          value={editForm.cc}
                          onChange={e => setEditForm(f => ({ ...f, cc: e.target.value }))}
                          placeholder="可选"
                          className="w-full px-2.5 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-400"
                        />
                      </div>
                    </div>
                    <div>
                      <label className="block text-xs text-gray-500 mb-1">正文</label>
                      <textarea
                        value={editForm.body}
                        onChange={e => setEditForm(f => ({ ...f, body: e.target.value }))}
                        rows={10}
                        className="w-full px-2.5 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-400 resize-y font-mono"
                      />
                      <div className="text-xs text-gray-400 mt-0.5">{editForm.body.length} 字符</div>
                    </div>
                  </div>
                ) : (
                  /* 查看模式 */
                  expanded === draft.draft_id && (
                    <div className="mt-3 p-3 bg-gray-50 rounded-lg text-sm text-gray-700 whitespace-pre-wrap max-h-64 overflow-y-auto">
                      {draft.body}
                    </div>
                  )
                )}

                <div className="flex gap-2 mt-3">
                  {isEditing ? (
                    <>
                      <button
                        onClick={() => saveEdit(draft.draft_id)}
                        disabled={saving === draft.draft_id}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-white bg-brand-600 rounded-lg hover:bg-brand-700 transition-colors disabled:opacity-50"
                      >
                        {saving === draft.draft_id ? <Loader2 size={14} className="animate-spin" /> : <CheckCircle2 size={14} />}
                        保存
                      </button>
                      <button
                        onClick={cancelEdit}
                        disabled={saving === draft.draft_id}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-gray-600 border border-gray-200 rounded-lg hover:bg-gray-50 transition-colors disabled:opacity-50"
                      >
                        <X size={14} /> 取消
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        onClick={() => setExpanded(expanded === draft.draft_id ? null : draft.draft_id)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-gray-600 border border-gray-200 rounded-lg hover:bg-gray-50 transition-colors"
                      >
                        <Eye size={14} /> {expanded === draft.draft_id ? '收起' : '查看正文'}
                      </button>
                      <button
                        onClick={() => startEdit(draft)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-brand-700 border border-brand-200 rounded-lg hover:bg-brand-50 transition-colors"
                      >
                        <Pencil size={14} /> 编辑
                      </button>
                      <button
                        onClick={() => send(draft.draft_id)}
                        disabled={sending === draft.draft_id}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-white bg-green-600 rounded-lg hover:bg-green-700 transition-colors disabled:opacity-50"
                      >
                        {sending === draft.draft_id ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
                        发送
                      </button>
                      <button
                        onClick={() => remove(draft.draft_id)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium text-red-600 border border-red-200 rounded-lg hover:bg-red-50 transition-colors"
                      >
                        <Trash2 size={14} /> 删除
                      </button>
                    </>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 统计中心页面
// ════════════════════════════════════════════════════════════
function StatsPage({ visible }: { visible: boolean }) {
  const [stats, setStats] = useState<StatsData | null>(null)
  const [health, setHealth] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [h, s] = await Promise.all([api.health(), api.getStats()])
      setHealth(h)
      setStats(s)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])

  // keep-alive 模式：首次挂载和切回页面时自动刷新
  useEffect(() => { if (visible) load() }, [visible, load])

  const reset = async () => {
    await api.resetStats()
    await load()
  }

  const agents = stats ? [
    { name: '分类器', icon: Inbox, data: stats.classifier },
    { name: '摘要器', icon: FileText, data: stats.summarizer },
    { name: '行动项提取', icon: CheckSquare, data: stats.action_extractor },
    { name: '起草器', icon: Sparkles, data: stats.drafter },
  ] : []

  return (
    <div className="p-8 max-w-5xl">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h2 className="text-lg font-semibold text-gray-900">统计中心</h2>
          <p className="text-sm text-gray-500 mt-0.5">Agent 运行数据与系统状态</p>
        </div>
        <div className="flex gap-2">
          <button onClick={load} className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium text-gray-600 border border-gray-200 rounded-lg hover:bg-gray-50 transition-colors">
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> 刷新
          </button>
          <button onClick={reset} className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium text-red-600 border border-red-200 rounded-lg hover:bg-red-50 transition-colors">
            <Trash2 size={14} /> 重置统计
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-600 flex items-center gap-2 mb-6">
          <AlertCircle size={16} /> {error}
        </div>
      )}

      {/* 系统状态 */}
      {health && (
        <div className="bg-white rounded-xl border border-gray-200 p-6 mb-6">
          <div className="flex items-center gap-2 mb-4">
            <TrendingUp size={18} className="text-brand-600" />
            <span className="text-sm font-semibold text-gray-900">系统状态</span>
          </div>
          <div className="flex gap-3">
            <Badge className={health.status === 'ok' ? 'bg-green-50 text-green-700 border-green-200' : 'bg-yellow-50 text-yellow-700 border-yellow-200'}>
              {health.status === 'ok' ? '正常运行' : '降级中'}
            </Badge>
            <Badge className={health.components?.api ? 'bg-green-50 text-green-700 border-green-200' : 'bg-red-50 text-red-700 border-red-200'}>API</Badge>
            <Badge className={health.components?.orchestrator ? 'bg-green-50 text-green-700 border-green-200' : 'bg-red-50 text-red-700 border-red-200'}>Orchestrator</Badge>
            <Badge className={health.components?.gmail ? 'bg-green-50 text-green-700 border-green-200' : 'bg-gray-50 text-gray-500 border-gray-200'}>Gmail</Badge>
          </div>
        </div>
      )}

      {/* 总 Token */}
      {stats && (
        <div className="bg-gradient-to-r from-brand-600 to-brand-700 rounded-xl p-6 mb-6 text-white">
          <div className="flex items-center gap-3">
            <div className="w-12 h-12 rounded-xl bg-white/20 flex items-center justify-center">
              <Zap size={24} />
            </div>
            <div>
              <div className="text-3xl font-bold">{stats.total_tokens}</div>
              <div className="text-sm text-brand-100">总 Token 消耗</div>
            </div>
          </div>
        </div>
      )}

      {/* 各 Agent 统计 */}
      {stats && (
        <div className="grid grid-cols-2 gap-4">
          {agents.map((agent, i) => {
            const Icon = agent.icon
            return (
              <div key={i} className="bg-white rounded-xl border border-gray-200 p-5">
                <div className="flex items-center gap-2 mb-4">
                  <div className="w-8 h-8 rounded-lg bg-brand-50 flex items-center justify-center">
                    <Icon size={16} className="text-brand-600" />
                  </div>
                  <span className="text-sm font-semibold text-gray-900">{agent.name}</span>
                </div>
                <div className="grid grid-cols-3 gap-4">
                  <div>
                    <div className="text-2xl font-bold text-gray-900">{agent.data.total_calls}</div>
                    <div className="text-xs text-gray-400 mt-0.5">调用次数</div>
                  </div>
                  <div>
                    <div className="text-2xl font-bold text-gray-900">{agent.data.total_tokens}</div>
                    <div className="text-xs text-gray-400 mt-0.5">Token</div>
                  </div>
                  <div>
                    <div className={cn('text-2xl font-bold', agent.data.total_errors > 0 ? 'text-red-600' : 'text-gray-900')}>
                      {agent.data.total_errors}
                    </div>
                    <div className="text-xs text-gray-400 mt-0.5">错误</div>
                  </div>
                </div>
                {agent.data.mode_usage && Object.keys(agent.data.mode_usage).length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mt-4 pt-4 border-t border-gray-50">
                    {Object.entries(agent.data.mode_usage).map(([mode, count]) => (
                      <Badge key={mode} className={modeColor(mode)}>{mode}: {count}</Badge>
                    ))}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 任务看板页面
// ════════════════════════════════════════════════════════════
function TaskBoardPage({ visible, onNavigateDetail }: { visible?: boolean; onNavigateDetail?: (email: EmailItem) => void }) {
  const [tasks, setTasks] = useState<TaskCard[]>([])
  const [loading, setLoading] = useState(true)
  const [noteDraft, setNoteDraft] = useState<Record<string, string>>({})
  const [toastMsg, setToastMsg] = useState<string | null>(null)

  const showToast = (m: string) => {
    setToastMsg(m)
    setTimeout(() => setToastMsg(null), 1800)
  }

  const loadTasks = useCallback(async () => {
    setLoading(true)
    try {
      const data = await api.listTasks()
      setTasks(data.tasks || [])
    } catch (e: any) {
      showToast('加载任务失败：' + (e?.message || '未知错误'))
    } finally {
      setLoading(false)
    }
  }, [])

  // keep-alive 模式：首次挂载和切回页面时自动刷新
  useEffect(() => { if (visible) loadTasks() }, [visible, loadTasks])

  // 完成状态切换
  const toggleComplete = async (t: TaskCard) => {
    try {
      const next = !t.completed
      // 本地乐观更新
      setTasks(prev => prev.map(x => x.id === t.id ? { ...x, completed: next, completed_at: next ? Date.now() / 1000 : null } : x))
      await api.updateTask(t.id, { completed: next })
    } catch (e: any) {
      await loadTasks()
      showToast(e?.message || '操作失败')
    }
  }

  // 删除卡片
  const removeCard = async (t: TaskCard) => {
    try {
      setTasks(prev => prev.filter(x => x.id !== t.id))
      await api.deleteTask(t.id)
      showToast('已删除')
    } catch (e: any) {
      await loadTasks()
      showToast(e?.message || '删除失败')
    }
  }

  // 保存备注
  const saveNote = async (t: TaskCard) => {
    const raw = noteDraft[t.id] ?? t.note
    const note = raw.slice(0, 20)
    try {
      setTasks(prev => prev.map(x => x.id === t.id ? { ...x, note } : x))
      await api.updateTask(t.id, { note })
      setNoteDraft(prev => {
        const next = { ...prev }
        delete next[t.id]
        return next
      })
      showToast('备注已保存')
    } catch (e: any) {
      await loadTasks()
      showToast(e?.message || '备注保存失败')
    }
  }

  // 打开邮件详情（需要来源邮件 id）
  const openSourceEmail = async (src: TaskSourceEmail) => {
    if (!onNavigateDetail) return
    if (!src.id) {
      showToast('该卡片无来源邮件ID')
      return
    }
    try {
      const email = await api.getEmail(src.id)
      onNavigateDetail(email)
    } catch (e: any) {
      showToast('打开邮件失败：' + (e?.message || '未知'))
    }
  }

  const pendingCount = tasks.filter(t => !t.completed).length
  const doneCount = tasks.filter(t => t.completed).length

  return (
    <div className="p-6 max-w-5xl">
      {/* 标题 + 统计 */}
      <div className="flex items-start justify-between mb-6">
        <div>
          <h2 className="text-lg font-semibold text-gray-900 mb-1">任务看板</h2>
          <p className="text-sm text-gray-500">
            从「智能处理」自动生成待办，可手动标记完成、添加备注、删除
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div className="px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-100 text-amber-700 text-xs font-medium">
            待办 {pendingCount}
          </div>
          <div className="px-3 py-1.5 rounded-lg bg-emerald-50 border border-emerald-100 text-emerald-700 text-xs font-medium">
            已完成 {doneCount}
          </div>
          <button
            onClick={() => { setLoading(true); loadTasks() }}
            className="p-2 rounded-lg border border-gray-200 hover:bg-gray-50 text-gray-500 transition-colors"
            title="刷新"
          >
            <RefreshCw size={16} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>

      {/* 列表 */}
      {loading ? (
        <div className="flex flex-col items-center justify-center py-24 text-gray-400">
          <Loader2 size={24} className="animate-spin mb-3" />
          <div className="text-sm">加载任务中...</div>
        </div>
      ) : tasks.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-24 bg-white rounded-xl border border-dashed border-gray-200">
          <ListTodo size={40} className="text-gray-300 mb-3" />
          <div className="text-sm text-gray-500 mb-1">暂无任务</div>
          <div className="text-xs text-gray-400">
            去「智能处理」里处理邮件，行动项会自动生成任务卡片
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {tasks.map(t => (
            <TaskCardItem
              key={t.id}
              t={t}
              noteDraft={noteDraft[t.id] ?? t.note}
              onToggle={() => toggleComplete(t)}
              onDelete={() => removeCard(t)}
              onNoteChange={(v) => setNoteDraft(prev => ({ ...prev, [t.id]: v.slice(0, 20) }))}
              onNoteSave={() => saveNote(t)}
              onOpenSource={t.source_email ? () => openSourceEmail(t.source_email!) : undefined}
            />
          ))}
        </div>
      )}

      {/* Toast */}
      {toastMsg && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 px-4 py-2 rounded-lg bg-gray-900/90 text-white text-sm shadow-lg z-50 animate-fadeIn">
          {toastMsg}
        </div>
      )}
    </div>
  )
}

// 截止日期渲染：超出今天标红，无截止显示灰字
function formatDeadline(dl: string | null): { text: string; overdue: boolean; none: boolean } {
  if (!dl) return { text: '无截止', overdue: false, none: true }
  // 截取 YYYY-MM-DD HH:MM
  const s = dl.replace('T', ' ').slice(0, 16)
  const today = new Date()
  today.setHours(23, 59, 59, 999)
  const d = new Date(s.replace(/-/g, '/'))
  const overdue = !isNaN(d.getTime()) && d.getTime() < today.getTime()
  return { text: s, overdue, none: false }
}

const PRIORITY_STYLE: Record<string, string> = {
  high: 'bg-rose-50 text-rose-700 border-rose-100',
  medium: 'bg-amber-50 text-amber-700 border-amber-100',
  low: 'bg-emerald-50 text-emerald-700 border-emerald-100',
}

const PRIORITY_LABEL: Record<string, string> = {
  high: '高', medium: '中', low: '低',
}

function TaskCardItem(props: {
  t: TaskCard
  noteDraft: string
  onToggle: () => void
  onDelete: () => void
  onNoteChange: (v: string) => void
  onNoteSave: () => void
  onOpenSource?: () => void
}) {
  const { t, noteDraft, onToggle, onDelete, onNoteChange, onNoteSave, onOpenSource } = props
  const dl = formatDeadline(t.deadline)
  const done = t.completed

  // 备注是否修改过
  const noteDirty = noteDraft !== t.note

  return (
    <div className={cn(
      'bg-white rounded-xl border transition-all',
      done ? 'bg-gray-50/80 border-gray-200 opacity-70' : 'bg-white border-gray-200 hover:border-brand-200 hover:shadow-sm',
    )}>
      <div className="p-4">
        <div className="flex items-start gap-3">
          {/* 完成复选圆 */}
          <button
            onClick={onToggle}
            className={cn(
              'mt-0.5 w-5 h-5 rounded-full border-2 flex items-center justify-center flex-shrink-0 transition-all',
              done
                ? 'bg-emerald-500 border-emerald-500 text-white'
                : 'border-gray-300 hover:border-brand-500 hover:bg-brand-50'
            )}
            aria-label={done ? '取消完成' : '标记为完成'}
          >
            {done ? <CheckSquare size={13} strokeWidth={3} /> : null}
          </button>

          {/* 内容 */}
          <div className="flex-1 min-w-0">
            <div className="flex items-start gap-2 flex-wrap mb-1.5">
              <div className={cn(
                'text-[15px] font-medium leading-snug flex-1 min-w-0 break-words',
                done ? 'text-gray-400 line-through' : 'text-gray-900'
              )}>
                {t.action}
              </div>
              <span className={cn(
                'px-2 py-0.5 rounded-md text-xs border font-medium flex-shrink-0',
                PRIORITY_STYLE[t.priority as string] || PRIORITY_STYLE.medium
              )}>
                {PRIORITY_LABEL[t.priority as string] || '中'}
              </span>
              {t.assignee && t.assignee !== '待定' && !done && (
                <span className="px-2 py-0.5 rounded-md text-xs border border-gray-200 text-gray-600 flex items-center gap-1 flex-shrink-0">
                  <User size={11} /> {t.assignee}
                </span>
              )}
            </div>

            {/* 截止日期 */}
            <div className={cn(
              'text-xs flex items-center gap-1.5 mb-2',
              done ? 'text-gray-400'
                : (dl.overdue ? 'text-rose-600 font-medium'
                  : (dl.none ? 'text-gray-400' : 'text-gray-600'))
            )}>
              <Clock size={12} />
              截止：{dl.text}
              {dl.overdue && !done && <AlertCircle size={12} />}
            </div>

            {/* 来源邮件 + 原文提示 */}
            {t.source_email && (
              <button
                onClick={onOpenSource}
                disabled={!onOpenSource}
                className={cn(
                  'text-xs inline-flex items-center gap-1.5 mb-2 px-2 py-1 rounded-md transition-colors max-w-full',
                  done
                    ? 'bg-gray-100 text-gray-400 cursor-default'
                    : 'bg-brand-50 text-brand-700 hover:bg-brand-100'
                )}
                title={t.source_text || undefined}
              >
                <Mail size={12} />
                <span className="truncate max-w-xs">
                  来源：{t.source_email.subject || '（无主题）'}
                  {t.source_email.sender && <> · {t.source_email.sender}</>}
                </span>
              </button>
            )}

            {/* 备注输入框 */}
            <div className="flex items-center gap-2 mt-2">
              <div className="relative flex-1">
                <Pencil size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400 pointer-events-none" />
                <input
                  type="text"
                  value={noteDraft}
                  onChange={e => onNoteChange(e.target.value)}
                  placeholder={done ? '（已完成，不支持备注）' : '添加备注（≤20字）'}
                  disabled={done}
                  maxLength={20}
                  className={cn(
                    'w-full pl-8 pr-10 py-1.5 rounded-lg border text-sm outline-none transition-colors',
                    done
                      ? 'bg-gray-50 border-gray-200 text-gray-400 cursor-not-allowed'
                      : (noteDirty
                        ? 'border-brand-300 bg-brand-50/30 focus:border-brand-500 focus:ring-2 focus:ring-brand-100'
                        : 'border-gray-200 focus:border-brand-400 focus:ring-2 focus:ring-brand-50')
                  )}
                />
                <span className={cn(
                  'absolute right-2 top-1/2 -translate-y-1/2 text-[10px]',
                  (noteDraft?.length ?? 0) >= 20 ? 'text-rose-500' : 'text-gray-400'
                )}>
                  {noteDraft?.length ?? 0}/20
                </span>
              </div>
              <button
                onClick={onNoteSave}
                disabled={done || !noteDirty}
                className={cn(
                  'px-3 py-1.5 text-xs font-medium rounded-lg transition-colors whitespace-nowrap',
                  done || !noteDirty
                    ? 'bg-gray-100 text-gray-400 cursor-not-allowed'
                    : 'bg-brand-600 text-white hover:bg-brand-700'
                )}
              >
                保存
              </button>
              <button
                onClick={onDelete}
                className="p-1.5 rounded-lg text-gray-400 hover:text-rose-600 hover:bg-rose-50 transition-colors"
                title="删除卡片"
              >
                <Trash2 size={15} />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 设置页面
// ════════════════════════════════════════════════════════════
function SettingsPage() {
  return (
    <div className="p-8 max-w-3xl">
      <h2 className="text-lg font-semibold text-gray-900 mb-1">设置</h2>
      <p className="text-sm text-gray-500 mb-6">系统配置与偏好</p>

      <div className="bg-white rounded-xl border border-gray-200 divide-y divide-gray-100">
        {[
          { label: 'LLM 模型', value: 'qwen-turbo (阿里百炼)', icon: Brain },
          { label: '邮件服务', value: 'Gmail API', icon: Mail },
          { label: '处理模式', value: 'Simple + Tool 双模式', icon: Sparkles },
          { label: 'Agent 数量', value: '4 个（分类/摘要/行动项/起草）', icon: Settings },
          { label: '后端端口', value: '8000', icon: Settings },
          { label: '前端端口', value: '5173', icon: Settings },
        ].map((item, i) => {
          const Icon = item.icon
          return (
            <div key={i} className="flex items-center gap-4 px-6 py-4">
              <Icon size={18} className="text-gray-400" />
              <span className="text-sm text-gray-500 flex-shrink-0 w-24">{item.label}</span>
              <span className="text-sm font-medium text-gray-900">{item.value}</span>
            </div>
          )
        })}
      </div>

      <div className="mt-6 p-4 bg-brand-50 border border-brand-100 rounded-xl">
        <div className="flex items-start gap-3">
          <Bell size={18} className="text-brand-600 mt-0.5" />
          <div>
            <div className="text-sm font-medium text-gray-900">系统信息</div>
            <p className="text-xs text-gray-500 mt-1">
              Smart Email Agent v0.2.0 - 邮件智能代理系统，支持 Gmail 读取、AI 分类/摘要/行动项提取/草稿起草。
              后端基于 FastAPI，前端基于 React + Tailwind CSS。
            </p>
          </div>
        </div>
      </div>
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 邮件详情页（完整原文）
// ════════════════════════════════════════════════════════════
function EmailDetailPage({ email, onBack }: { email: EmailItem; onBack: () => void }) {
  const [fullEmail, setFullEmail] = useState<EmailItem>(email)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    // 重新拉取完整邮件内容
    let cancelled = false
    setLoading(true)
    api.getEmail(email.id).then(data => {
      if (!cancelled && data?.email) {
        setFullEmail({
          ...email,
          body: data.email.body || email.body || email.snippet || '',
          snippet: data.email.snippet || email.snippet || '',
        })
      }
    }).catch(() => { }).finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [email.id])

  return (
    <div className="p-8 max-w-4xl mx-auto">
      {/* 返回按钮 */}
      <button
        onClick={onBack}
        className="flex items-center gap-2 text-sm text-gray-600 hover:text-brand-600 mb-6 transition-colors"
      >
        <ArrowLeft size={18} />
        返回收件箱
      </button>

      {/* 邮件卡片 */}
      <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden">
        {/* 头部信息 */}
        <div className="p-8 border-b border-gray-100">
          <h1 className="text-xl font-bold text-gray-900 mb-4 leading-snug">{fullEmail.subject}</h1>
          <div className="flex items-center gap-3 text-sm">
            <div className="w-10 h-10 rounded-full bg-gradient-to-br from-brand-400 to-brand-600 flex items-center justify-center text-white font-medium flex-shrink-0">
              {fullEmail.sender?.[0]?.toUpperCase() || '?'}
            </div>
            <div className="flex-1 min-w-0">
              <div className="font-medium text-gray-900 truncate">{fullEmail.sender}</div>
              <div className="text-xs text-gray-400">发送给: {fullEmail.to || '(未指定)'}</div>
            </div>
            <div className="text-xs text-gray-400 flex-shrink-0">{fullEmail.date}</div>
            {fullEmail.is_unread && <Badge className="bg-blue-50 text-blue-700 border-blue-200 flex-shrink-0">未读</Badge>}
          </div>
        </div>

        {/* 邮件正文 */}
        <div className="p-8">
          <div className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-4">邮件正文</div>
          {loading ? (
            <div className="flex items-center gap-2 text-sm text-gray-400 py-8 justify-center">
              <Loader2 size={20} className="animate-spin" />
              加载中...
            </div>
          ) : fullEmail.body || fullEmail.snippet ? (
            <div className="text-[15px] text-gray-800 whitespace-pre-wrap leading-8 font-light">
              {fullEmail.body || fullEmail.snippet}
            </div>
          ) : (
            <div className="text-sm text-gray-400 italic flex items-center gap-2 py-8 justify-center bg-gray-50 rounded-lg border border-dashed border-gray-200">
              <AlertCircle size={20} />
              该邮件无正文内容
            </div>
          )}
        </div>

        {/* 标签信息 */}
        {fullEmail.label_ids && fullEmail.label_ids.length > 0 && (
          <div className="px-8 pb-6">
            <div className="text-xs text-gray-400 mb-2">标签</div>
            <div className="flex flex-wrap gap-1.5">
              {fullEmail.label_ids.map(tag => (
                <Badge key={tag} className="bg-gray-50 text-gray-500 border-gray-200">{tag}</Badge>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 对话搜索页面
// ════════════════════════════════════════════════════════════
interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  emails?: EmailItem[]
}

// 搜索记录 localStorage 持久化：按日期分键，仅保留当天记录
const SEARCH_STORAGE_PREFIX = 'email_search_'

function todayStorageKey(): string {
  const d = new Date()
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${SEARCH_STORAGE_PREFIX}${y}-${m}-${day}`
}

const DEFAULT_SEARCH_MESSAGES: ChatMessage[] = [
  { role: 'assistant', content: '你好！我是邮件搜索助手。你可以用自然语言描述你想找的邮件，例如:\n- "上周关于项目进度的邮件"\n- "Google 发来的安全通知"\n- "包含会议邀请的邮件"' },
]

function SearchPage({ onNavigateDetail }: { onNavigateDetail?: (email: EmailItem) => void }) {
  // 惰性初始化：挂载即从 localStorage 读取今天的记录，避免异步 setMessages 与保存 effect 竞态
  const [messages, setMessages] = useState<ChatMessage[]>(() => {
    try {
      const key = todayStorageKey()
      const saved = localStorage.getItem(key)
      if (saved) {
        const parsed = JSON.parse(saved)
        if (Array.isArray(parsed) && parsed.length > 0) {
          console.log('[SearchPage] 已恢复今天的搜索记录：', key, '共', parsed.length, '条')
          return parsed
        }
      }
    } catch (e) {
      console.warn('[SearchPage] 加载搜索记录失败：', e)
    }
    return DEFAULT_SEARCH_MESSAGES
  })
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)

  // 挂载时清理非当天的旧记录（只保留今天）
  useEffect(() => {
    const key = todayStorageKey()
    try {
      for (let i = localStorage.length - 1; i >= 0; i--) {
        const k = localStorage.key(i)
        if (k && k.startsWith(SEARCH_STORAGE_PREFIX) && k !== key) {
          localStorage.removeItem(k)
          console.log('[SearchPage] 已清理过期搜索记录：', k)
        }
      }
    } catch (e) {
      console.warn('[SearchPage] 清理旧搜索记录失败：', e)
    }
  }, [])

  // messages 变化时持久化到 localStorage（仅当天）
  useEffect(() => {
    const key = todayStorageKey()
    try {
      localStorage.setItem(key, JSON.stringify(messages))
      console.log('[SearchPage] 搜索记录已保存到 localStorage：', key, '共', messages.length, '条')
    } catch (e) {
      console.warn('[SearchPage] 保存搜索记录失败：', e)
    }
  }, [messages])

  const handleSearch = async () => {
    if (!input.trim() || loading) return
    const userMsg = input.trim()
    setInput('')
    setMessages(prev => [...prev, { role: 'user', content: userMsg }])
    setLoading(true)
    try {
      const data = await api.searchEmails(userMsg)
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: data.answer || `找到了 ${data.emails?.length || 0} 封相关邮件:`,
        emails: data.emails || [],
      }])
    } catch (e: any) {
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: `搜索失败: ${e.message}。请确认后端向量搜索服务已启动。`,
      }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-col h-[calc(100vh-4rem)] max-w-3xl mx-auto">
      {/* 对话区域 */}
      <div className="flex-1 overflow-y-auto p-6 space-y-4">
        {messages.map((msg, i) => (
          <div key={i} className={cn('flex gap-3', msg.role === 'user' ? 'flex-row-reverse' : '')}>
            <div className={cn(
              'w-8 h-8 rounded-full flex items-center justify-center flex-shrink-0 text-white text-sm font-medium',
              msg.role === 'user' ? 'bg-gray-600' : 'bg-brand-600'
            )}>
              {msg.role === 'user' ? '我' : <Brain size={16} />}
            </div>
            <div className={cn('flex-1 min-w-0', msg.role === 'user' ? 'flex justify-end' : '')}>
              <div className={cn(
                'inline-block rounded-xl px-4 py-3 text-sm leading-relaxed',
                msg.role === 'user'
                  ? 'bg-brand-600 text-white'
                  : 'bg-white border border-gray-200 text-gray-800'
              )}>
                <p className="whitespace-pre-wrap">{msg.content}</p>
              </div>
              {/* 搜索到的邮件列表 */}
              {msg.emails && msg.emails.length > 0 && (
                <div className="mt-3 space-y-2">
                  {msg.emails.map((email, j) => (
                    <div
                      key={j}
                      onClick={() => onNavigateDetail?.(email)}
                      className="p-3 bg-white border border-gray-200 rounded-lg hover:border-brand-300 hover:shadow-sm cursor-pointer transition-all"
                    >
                      <div className="flex items-center gap-2 mb-1">
                        <span className="text-sm font-medium text-gray-900 truncate flex-1">{email.subject}</span>
                        <span className="text-xs text-gray-400 flex-shrink-0">{formatTime(email.date)}</span>
                      </div>
                      <div className="text-xs text-gray-500 truncate">{email.sender}</div>
                      {email.snippet && <div className="text-xs text-gray-400 mt-1 line-clamp-2">{email.snippet}</div>}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ))}
        {loading && (
          <div className="flex gap-3">
            <div className="w-8 h-8 rounded-full bg-brand-600 flex items-center justify-center flex-shrink-0 text-white">
              <Brain size={16} />
            </div>
            <div className="bg-white border border-gray-200 rounded-xl px-4 py-3">
              <Loader2 size={18} className="animate-spin text-gray-400" />
            </div>
          </div>
        )}
      </div>

      {/* 输入框 */}
      <div className="p-4 border-t border-gray-200 bg-white">
        <div className="flex gap-2">
          <input
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSearch() } }}
            placeholder="描述你想找的邮件..."
            className="flex-1 px-4 py-2.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-brand-400 focus:ring-2 focus:ring-brand-100"
            disabled={loading}
          />
          <button
            onClick={handleSearch}
            disabled={loading || !input.trim()}
            className="px-5 py-2.5 text-sm font-medium text-white bg-brand-600 rounded-lg hover:bg-brand-700 transition-colors disabled:opacity-50 flex items-center gap-2"
          >
            {loading ? <Loader2 size={16} className="animate-spin" /> : <Search size={16} />}
            搜索
          </button>
        </div>
      </div>
    </div>
  )
}

// ════════════════════════════════════════════════════════════
// 主 App
// ════════════════════════════════════════════════════════════
export default function App() {
  const [page, setPage] = useState<Page>('inbox')
  const [sharedTaskId, setSharedTaskId] = useState<string>('')
  const [detailEmail, setDetailEmail] = useState<EmailItem | null>(null)
  const [processVersion, setProcessVersion] = useState(0)
  // 已挂载过的页面集合（实现 keep-alive：切走不卸载，切回不重新请求）
  const [mounted, setMounted] = useState<Set<Page>>(() => new Set(['inbox']))

  const navigateToDetail = (email: EmailItem) => {
    setDetailEmail(email)
    setPage('email_detail')
  }

  // 通知所有页面：有新的处理完成
  const bumpProcessVersion = () => setProcessVersion(v => v + 1)

  // 首次访问某页面时加入 mounted 集合，之后保持挂载
  useEffect(() => {
    setMounted(prev => {
      if (prev.has(page)) return prev
      const next = new Set(prev)
      next.add(page)
      return next
    })
  }, [page])

  const pageConfig: Record<Page, { title: string; component: React.ReactNode }> = {
    inbox: { title: '收件箱', component: <InboxPage onNavigateProcess={() => setPage('process')} onSetTaskId={setSharedTaskId} onNavigateDetail={navigateToDetail} processVersion={processVersion} /> },
    email_detail: { title: '邮件详情', component: detailEmail ? <EmailDetailPage email={detailEmail} onBack={() => setPage('inbox')} /> : <div /> },
    search: { title: '对话搜索', component: <SearchPage onNavigateDetail={navigateToDetail} /> },
    process: { title: '智能处理', component: <ProcessPage key={sharedTaskId || 'static'} initialTaskId={sharedTaskId || undefined} onProcessingComplete={bumpProcessVersion} /> },
    task_board: { title: '任务看板', component: <TaskBoardPage visible={page === 'task_board'} onNavigateDetail={navigateToDetail} /> },
    drafts: { title: '草稿箱', component: <DraftsPage visible={page === 'drafts'} /> },
    stats: { title: '统计中心', component: <StatsPage visible={page === 'stats'} /> },
    settings: { title: '设置', component: <SettingsPage /> },
  }

  return (
    <div className="flex h-screen bg-gray-50 overflow-hidden">
      <Sidebar active={page} onChange={setPage} />
      <main className="flex-1 flex flex-col min-w-0 h-screen">
        <TopBar title={pageConfig[page].title} />
        <div className="flex-1 overflow-y-auto min-h-0">
          {/* keep-alive 模式：只挂载已访问过的页面，用 CSS 控制显隐，避免切回时重新请求 */}
          {(Object.keys(pageConfig) as Page[]).filter(p => mounted.has(p)).map(p => (
            <div key={p} className={p === page ? 'h-full' : 'hidden'}>
              {pageConfig[p].component}
            </div>
          ))}
        </div>
      </main>
    </div>
  )
}
