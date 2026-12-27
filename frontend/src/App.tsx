import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Bell,
  CheckCircle2,
  Clock,
  FileCheck2,
  Headphones,
  MessageSquare,
  Package,
  PhoneCall,
  PlusCircle,
  RefreshCw,
  Search,
  Send,
  Settings2,
  ShieldAlert,
  Sparkles,
  UserCheck,
} from 'lucide-react'

interface BrandConfig {
  brand: string
  tone: string
  allowed_actions: string[]
  languages: string[]
  updated_at?: string
}

interface AuditEntry {
  idempotency_key: string
  awb: string
  action: string
  status: string
  payload?: Record<string, unknown>
  created_at: string
  updated_at: string
}

interface Metrics {
  contacted: number
  awaiting_reply: number
  resolved: number
  rescued: number
  rescued_pct: number
  rto: number
  escalated: number
  opted_out: number
  median_time_to_resolve_min: number
  total_cost_inr: number
  cost_per_rescued_inr: number
}

interface Conversation {
  id: string
  awb: string
  brand: string
  reason_code: string
  attempt_no: number
  payment_mode: string
  cod_amount: number
  customer_name: string
  customer_city: string
  customer_pincode: string
  preferred_language: string | null
  detected_language: string | null
  status: string
  stage: string
  pending_action: { action: string; payload: Record<string, unknown> } | null
  resolved_action: string | null
  resolved_payload: Record<string, unknown> | null
  reminder_sent: number
  opted_out: number
  human_takeover: number
  estimated_cost_inr: number
  created_at: string
  updated_at: string
}

interface Message {
  id: string
  role: 'assistant' | 'customer' | 'operator'
  text: string
  masked_text?: string
  created_at: string
}

interface TimelineEvent {
  id: string
  event_type: string
  summary: string
  created_at: string
}

interface VoiceCall {
  id: string
  provider: string
  call_sid: string
  language: string
  status: string
  script: string
  outcome: string | null
  created_at: string
}

const STATUS_STYLES: Record<string, string> = {
  awaiting_reply: 'bg-amber-100 text-amber-800 border-amber-200',
  resolved: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  escalated: 'bg-rose-100 text-rose-800 border-rose-200',
  opted_out: 'bg-slate-200 text-slate-700 border-slate-300',
  human_takeover: 'bg-indigo-100 text-indigo-800 border-indigo-200',
}

function fmtTime(iso: string) {
  try {
    return new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })
  } catch {
    return ''
  }
}

export default function App() {
  const [metrics, setMetrics] = useState<Metrics | null>(null)
  const [items, setItems] = useState<Conversation[]>([])
  const [brands, setBrands] = useState<string[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<{
    conversation: Conversation
    messages: Message[]
    timeline: TimelineEvent[]
    voice_calls?: VoiceCall[]
  } | null>(null)

  const [statusFilter, setStatusFilter] = useState('all')
  const [reasonFilter, setReasonFilter] = useState('all')
  const [brandFilter, setBrandFilter] = useState('all')
  const [langFilter, setLangFilter] = useState('all')
  const [search, setSearch] = useState('')

  const [chatInput, setChatInput] = useState('')
  const [replyMode, setReplyMode] = useState<'customer' | 'operator'>('customer')
  const [showMasked, setShowMasked] = useState(false)
  const [busy, setBusy] = useState(false)

  const [activeTab, setActiveTab] = useState<'console' | 'brands' | 'audit'>('console')
  const [auditItems, setAuditItems] = useState<AuditEntry[]>([])
  const [brandConfigs, setBrandConfigs] = useState<BrandConfig[]>([])
  const [brandOptions, setBrandOptions] = useState<{ tones: string[]; actions: string[]; languages: string[] }>({
    tones: ['friendly', 'formal', 'concise'],
    actions: ['reattempt', 'address_update', 'prepaid', 'rto'],
    languages: ['en', 'hinglish', 'hi', 'ta'],
  })
  const [savedBanner, setSavedBanner] = useState<string | null>(null)

  const loadBrands = useCallback(async () => {
    const res = await fetch('/api/brands')
    if (res.ok) {
      const data = await res.json()
      setBrandConfigs(data.items || [])
      if (data.options) setBrandOptions(data.options)
    }
  }, [])

  const loadAudit = useCallback(async () => {
    const res = await fetch('/api/audit')
    if (res.ok) {
      const data = await res.json()
      setAuditItems(data.items || [])
    }
  }, [])

  const loadList = useCallback(async () => {
    const params = new URLSearchParams()
    if (statusFilter !== 'all') params.set('status', statusFilter)
    if (reasonFilter !== 'all') params.set('reason_code', reasonFilter)
    if (brandFilter !== 'all') params.set('brand', brandFilter)
    if (langFilter !== 'all') params.set('language', langFilter)
    if (search.trim()) params.set('q', search.trim())

    const [mRes, lRes] = await Promise.all([
      fetch('/api/metrics'),
      fetch(`/api/conversations?${params.toString()}`),
    ])
    if (mRes.ok) setMetrics(await mRes.json())
    if (lRes.ok) {
      const data = await lRes.json()
      setItems(data.items || [])
      setBrands(data.brands || [])
    }
  }, [statusFilter, reasonFilter, brandFilter, langFilter, search])

  const loadDetail = useCallback(async (id: string) => {
    const res = await fetch(`/api/conversations/${id}`)
    if (res.ok) {
      setDetail(await res.json())
    }
  }, [])

  useEffect(() => {
    loadList()
    loadBrands()
  }, [loadList, loadBrands])

  // Auto-load the pilot pack on first page load when the database is empty
  // (e.g. a fresh Vercel /tmp instance); the manual button remains as a fallback.
  const autoSeedAttempted = useRef(false)
  useEffect(() => {
    if (autoSeedAttempted.current) return
    autoSeedAttempted.current = true
    let cancelled = false
    ;(async () => {
      try {
        const res = await fetch('/api/metrics')
        const data = res.ok ? await res.json() : null
        if (cancelled || !data || (data.contacted ?? 0) > 0) return
        await fetch('/api/demo/seed', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ count: 15 }),
        })
        if (!cancelled) await loadList()
      } catch {
        // Manual "Load Pilot NDRs" button remains the fallback.
      }
    })()
    return () => {
      cancelled = true
    }
  }, [loadList])

  const updateBrandLocal = (brandName: string, patch: Partial<BrandConfig>) => {
    setBrandConfigs((prev) => prev.map((b) => (b.brand === brandName ? { ...b, ...patch } : b)))
  }

  const toggleBrandListItem = (brandName: string, field: 'allowed_actions' | 'languages', val: string) => {
    setBrandConfigs((prev) =>
      prev.map((b) => {
        if (b.brand !== brandName) return b
        const exists = b[field].includes(val)
        const next = exists ? b[field].filter((x) => x !== val) : [...b[field], val]
        if (next.length === 0) return b
        return { ...b, [field]: next }
      }),
    )
  }

  const saveBrand = async (cfg: BrandConfig) => {
    setBusy(true)
    try {
      const res = await fetch(`/api/brands/${encodeURIComponent(cfg.brand)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          tone: cfg.tone,
          allowed_actions: cfg.allowed_actions,
          languages: cfg.languages,
        }),
      })
      if (res.ok) {
        setSavedBanner(`Saved ${cfg.brand} policy`)
        setTimeout(() => setSavedBanner(null), 2500)
        await loadBrands()
      }
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (selectedId) loadDetail(selectedId)
  }, [selectedId, loadDetail])

  useEffect(() => {
    if (!selectedId && items.length > 0) {
      setSelectedId(items[0].id)
    }
  }, [items, selectedId])

  const handleSeedDemo = async () => {
    setBusy(true)
    try {
      const res = await fetch('/api/demo/seed', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ count: 15 }),
      })
      if (res.ok) {
        await loadList()
        // Explicitly open the first conversation so the detail pane populates
        // even when a stale selectedId from a previous (ephemeral) DB exists.
        const listRes = await fetch('/api/conversations')
        const data = listRes.ok ? await listRes.json() : null
        if (data?.items?.length) setSelectedId(data.items[0].id)
      }
    } finally {
      setBusy(false)
    }
  }

  const handleCreateSandboxNdr = async () => {
    setBusy(true)
    try {
      const res = await fetch('/api/sandbox/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason_code: 'CUSTOMER_NOT_REACHABLE', language: 'hinglish', customer_name: 'Aarav Mehta' }),
      })
      if (res.ok) {
        const data = await res.json()
        await loadList()
        if (data.conversation_id) setSelectedId(data.conversation_id)
      }
    } finally {
      setBusy(false)
    }
  }

  const handleSend = async () => {
    if (!detail || !chatInput.trim()) return
    setBusy(true)
    const text = chatInput.trim()
    setChatInput('')
    try {
      const endpoint =
        replyMode === 'customer'
          ? `/api/conversations/${detail.conversation.id}/customer-reply`
          : `/api/conversations/${detail.conversation.id}/human-reply`
      await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      })
      await Promise.all([loadDetail(detail.conversation.id), loadList()])
    } finally {
      setBusy(false)
    }
  }

  const handleTakeoverToggle = async () => {
    if (!detail) return
    setBusy(true)
    const next = !detail.conversation.human_takeover
    try {
      await fetch(`/api/conversations/${detail.conversation.id}/takeover`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active: next }),
      })
      setReplyMode(next ? 'operator' : 'customer')
      await Promise.all([loadDetail(detail.conversation.id), loadList()])
    } finally {
      setBusy(false)
    }
  }

  const handleReminder = async () => {
    if (!detail) return
    setBusy(true)
    try {
      await fetch(`/api/conversations/${detail.conversation.id}/reminder`, { method: 'POST' })
      await Promise.all([loadDetail(detail.conversation.id), loadList()])
    } finally {
      setBusy(false)
    }
  }

  const handleVoiceCall = async () => {
    if (!detail) return
    setBusy(true)
    try {
      await fetch(`/api/conversations/${detail.conversation.id}/voice-call`, { method: 'POST' })
      await Promise.all([loadDetail(detail.conversation.id), loadList()])
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-slate-50">
      {/* Header */}
      <header className="bg-slate-900 text-white px-6 py-3.5 flex items-center justify-between border-b border-slate-800">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-emerald-500 flex items-center justify-center">
            <Package className="w-5 h-5 text-white" />
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-tight leading-none">Dellivery NDR Rescue</h1>
            <p className="text-xs text-slate-400 mt-0.5">WhatsApp AI Ops Console · Multilingual · PII Masked</p>
          </div>
        </div>
        <div className="flex items-center gap-2.5">
          <div className="flex rounded-md bg-slate-800 p-0.5 border border-slate-700 mr-1">
            <button
              onClick={() => setActiveTab('console')}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium rounded cursor-pointer ${
                activeTab === 'console' ? 'bg-slate-600 text-white' : 'text-slate-300 hover:text-white'
              }`}
            >
              <MessageSquare className="w-3.5 h-3.5" />
              Conversations
            </button>
            <button
              onClick={() => {
                setActiveTab('brands')
                loadBrands()
              }}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium rounded cursor-pointer ${
                activeTab === 'brands' ? 'bg-slate-600 text-white' : 'text-slate-300 hover:text-white'
              }`}
            >
              <Settings2 className="w-3.5 h-3.5" />
              Brand Config
            </button>
            <button
              onClick={() => {
                setActiveTab('audit')
                loadAudit()
              }}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium rounded cursor-pointer ${
                activeTab === 'audit' ? 'bg-slate-600 text-white' : 'text-slate-300 hover:text-white'
              }`}
            >
              <FileCheck2 className="w-3.5 h-3.5" />
              Audit Trail
            </button>
          </div>
          <button
            onClick={handleCreateSandboxNdr}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 transition cursor-pointer"
          >
            <PlusCircle className="w-3.5 h-3.5" />
            New Sandbox NDR
          </button>
          <button
            onClick={handleSeedDemo}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 transition cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            {busy ? 'Loading pilot NDRs…' : 'Load Pilot NDRs'}
          </button>
          <button
            onClick={() => {
              loadList()
              if (selectedId) loadDetail(selectedId)
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-slate-800 hover:bg-slate-700 border border-slate-700 transition cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>
      </header>

      {/* KPI Strip */}
      <section className="px-6 py-3.5 grid grid-cols-2 md:grid-cols-5 gap-3 bg-white border-b border-slate-200">
        <KpiCard label="Contacted" value={metrics?.contacted ?? 0} icon={<MessageSquare className="w-4 h-4 text-slate-500" />} />
        <KpiCard label="Resolved" value={metrics?.resolved ?? 0} icon={<CheckCircle2 className="w-4 h-4 text-emerald-600" />} />
        <KpiCard
          label="Rescued %"
          value={`${metrics?.rescued_pct ?? 0}%`}
          sub={`${metrics?.rescued ?? 0} saved · ${metrics?.rto ?? 0} RTO`}
          icon={<Sparkles className="w-4 h-4 text-emerald-600" />}
        />
        <KpiCard
          label="Median Resolve"
          value={`${metrics?.median_time_to_resolve_min ?? 0} min`}
          sub="Target < 120 min"
          icon={<Clock className="w-4 h-4 text-amber-600" />}
        />
        <KpiCard
          label="₹ Cost / Rescued"
          value={`₹${(metrics?.cost_per_rescued_inr ?? 0).toFixed(2)}`}
          sub={`Escalated: ${metrics?.escalated ?? 0} · Opt-out: ${metrics?.opted_out ?? 0}`}
          icon={<ShieldAlert className="w-4 h-4 text-indigo-600" />}
        />
      </section>

      {/* Main Workspace */}
      {activeTab === 'audit' ? (
        <main className="flex-1 p-6 max-w-6xl w-full mx-auto space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-lg font-semibold text-slate-900">Idempotency & Write-Ahead Audit Trail</h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Every TMS write-back uses a deterministic Idempotency-Key so retries after dropped responses never double-book.
              </p>
            </div>
            <button
              onClick={loadAudit}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-white border border-slate-300 hover:bg-slate-50 cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              Refresh Audit
            </button>
          </div>
          <div className="bg-white rounded-xl border border-slate-200 overflow-hidden shadow-xs">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-4 py-2.5 font-semibold">AWB</th>
                  <th className="px-4 py-2.5 font-semibold">Action</th>
                  <th className="px-4 py-2.5 font-semibold">Status</th>
                  <th className="px-4 py-2.5 font-semibold">Idempotency Key</th>
                  <th className="px-4 py-2.5 font-semibold">Payload</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {auditItems.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-8 text-center text-slate-500">
                      No TMS write-back intents recorded yet.
                    </td>
                  </tr>
                ) : (
                  auditItems.map((row) => (
                    <tr key={row.idempotency_key} className="hover:bg-slate-50">
                      <td className="px-4 py-2.5 font-medium text-slate-900">{row.awb}</td>
                      <td className="px-4 py-2.5">{row.action}</td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${
                            row.status === 'succeeded'
                              ? 'bg-emerald-100 text-emerald-800 border-emerald-200'
                              : row.status === 'failed'
                                ? 'bg-rose-100 text-rose-800 border-rose-200'
                                : 'bg-amber-100 text-amber-800 border-amber-200'
                          }`}
                        >
                          {row.status}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-[11px] text-slate-600">{row.idempotency_key}</td>
                      <td className="px-4 py-2.5 font-mono text-[11px] text-slate-600 truncate max-w-xs">
                        {row.payload ? JSON.stringify(row.payload) : '—'}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </main>
      ) : activeTab === 'brands' ? (
        <main className="flex-1 p-6 max-w-6xl w-full mx-auto space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-lg font-semibold text-slate-900">Per-Brand Policy Configuration (G2)</h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Configure tone, allowed write-back actions, and supported languages per D2C brand. Changes apply immediately to new turns.
              </p>
            </div>
            {savedBanner && (
              <span className="text-xs font-medium px-3 py-1.5 rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200">
                {savedBanner}
              </span>
            )}
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {brandConfigs.map((cfg) => (
              <div key={cfg.brand} className="bg-white rounded-xl border border-slate-200 p-4 space-y-3 shadow-xs">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-slate-900">{cfg.brand}</h3>
                  <select
                    value={cfg.tone}
                    onChange={(e) => updateBrandLocal(cfg.brand, { tone: e.target.value })}
                    className="text-xs border border-slate-300 rounded px-2 py-1 bg-slate-50"
                  >
                    {brandOptions.tones.map((t) => (
                      <option key={t} value={t}>Tone: {t}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <div className="text-[11px] font-medium text-slate-500 mb-1.5">Allowed Actions</div>
                  <div className="flex flex-wrap gap-1.5">
                    {brandOptions.actions.map((act) => {
                      const on = cfg.allowed_actions.includes(act)
                      return (
                        <button
                          key={act}
                          onClick={() => toggleBrandListItem(cfg.brand, 'allowed_actions', act)}
                          className={`text-[11px] px-2.5 py-1 rounded-full border cursor-pointer transition ${
                            on ? 'bg-emerald-600 text-white border-emerald-600' : 'bg-white text-slate-600 border-slate-300'
                          }`}
                        >
                          {act.replace('_', ' ')}
                        </button>
                      )
                    })}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] font-medium text-slate-500 mb-1.5">Supported Languages</div>
                  <div className="flex flex-wrap gap-1.5">
                    {brandOptions.languages.map((l) => {
                      const on = cfg.languages.includes(l)
                      return (
                        <button
                          key={l}
                          onClick={() => toggleBrandListItem(cfg.brand, 'languages', l)}
                          className={`text-[11px] px-2.5 py-1 rounded-full border uppercase cursor-pointer transition ${
                            on ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-600 border-slate-300'
                          }`}
                        >
                          {l}
                        </button>
                      )
                    })}
                  </div>
                </div>
                <div className="pt-1 flex justify-end">
                  <button
                    onClick={() => saveBrand(cfg)}
                    disabled={busy}
                    className="px-3 py-1.5 text-xs font-medium rounded-md bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 cursor-pointer"
                  >
                    Save Policy
                  </button>
                </div>
              </div>
            ))}
          </div>
        </main>
      ) : (
      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-0 overflow-hidden">
        {/* Left Sidebar: Filters & NDR List */}
        <aside className="lg:col-span-3 border-r border-slate-200 bg-white flex flex-col min-h-0">
          <div className="p-3 border-b border-slate-200 space-y-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search AWB, brand, name..."
                className="w-full pl-8 pr-2.5 py-1.5 text-xs border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="text-xs border border-slate-300 rounded px-2 py-1">
                <option value="all">All Status</option>
                <option value="awaiting_reply">Awaiting Reply</option>
                <option value="resolved">Resolved</option>
                <option value="escalated">Escalated</option>
                <option value="human_takeover">Human Takeover</option>
                <option value="opted_out">Opted Out</option>
              </select>
              <select value={reasonFilter} onChange={(e) => setReasonFilter(e.target.value)} className="text-xs border border-slate-300 rounded px-2 py-1">
                <option value="all">All Reasons</option>
                <option value="CUSTOMER_NOT_REACHABLE">Not Reachable</option>
                <option value="ADDRESS_ISSUE">Address Issue</option>
                <option value="FUTURE_DELIVERY_REQUESTED">Future Delivery</option>
                <option value="CUSTOMER_REFUSED">Refused</option>
                <option value="COD_NOT_READY">COD Not Ready</option>
              </select>
              <select value={brandFilter} onChange={(e) => setBrandFilter(e.target.value)} className="text-xs border border-slate-300 rounded px-2 py-1">
                <option value="all">All Brands</option>
                {brands.map((b) => (
                  <option key={b} value={b}>{b}</option>
                ))}
              </select>
              <select value={langFilter} onChange={(e) => setLangFilter(e.target.value)} className="text-xs border border-slate-300 rounded px-2 py-1">
                <option value="all">All Langs</option>
                <option value="en">English</option>
                <option value="hinglish">Hinglish</option>
                <option value="hi">Hindi</option>
                <option value="ta">Tamil</option>
              </select>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-slate-100 max-h-[calc(100vh-220px)]">
            {items.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500">
                No NDR conversations yet. Click <strong>Load Pilot NDRs</strong> above to reload the pilot pack.
              </div>
            ) : (
              items.map((item) => (
                <button
                  key={item.id}
                  onClick={() => setSelectedId(item.id)}
                  className={`w-full text-left p-3 hover:bg-slate-50 transition cursor-pointer ${
                    selectedId === item.id ? 'bg-emerald-50/70 border-l-4 border-emerald-600' : ''
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900 truncate">{item.awb}</span>
                    <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${STATUS_STYLES[item.status] || 'bg-slate-100 text-slate-700'}`}>
                      {item.status.replace('_', ' ')}
                    </span>
                  </div>
                  <div className="text-xs text-slate-600 mt-1 truncate">
                    {item.brand} · {item.customer_name}
                  </div>
                  <div className="flex items-center justify-between text-[10px] text-slate-500 mt-1">
                    <span className="truncate">{item.reason_code}</span>
                    <span className="uppercase font-medium">{item.detected_language || item.preferred_language || 'en'}</span>
                  </div>
                </button>
              ))
            )}
          </div>
        </aside>

        {/* Center: WhatsApp-style Conversation View */}
        <section className="lg:col-span-6 flex flex-col border-r border-slate-200 min-h-0">
          {detail ? (
            <>
              <div className="px-4 py-2.5 bg-white border-b border-slate-200 flex items-center justify-between gap-2 flex-wrap">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold">{detail.conversation.customer_name}</span>
                    <span className="text-xs text-slate-500">{detail.conversation.awb}</span>
                    <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${STATUS_STYLES[detail.conversation.status] || ''}`}>
                      {detail.conversation.status.replace('_', ' ')}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-500">
                    {detail.conversation.brand} · {detail.conversation.reason_code} · COD ₹{detail.conversation.cod_amount}
                  </p>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => setShowMasked((s) => !s)}
                    className={`text-[11px] px-2.5 py-1 rounded border cursor-pointer ${
                      showMasked ? 'bg-amber-50 border-amber-300 text-amber-800' : 'bg-white border-slate-300 text-slate-600'
                    }`}
                  >
                    {showMasked ? 'PII Masked View' : 'Show PII Masked'}
                  </button>
                  <button
                    onClick={handleReminder}
                    disabled={busy || detail.conversation.opted_out === 1}
                    className="inline-flex items-center gap-1 text-[11px] px-2.5 py-1 rounded border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                  >
                    <Bell className="w-3 h-3" />
                    Reminder
                  </button>
                  <button
                    onClick={handleVoiceCall}
                    disabled={busy || detail.conversation.opted_out === 1}
                    className="inline-flex items-center gap-1 text-[11px] px-2.5 py-1 rounded border border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100 disabled:opacity-50 cursor-pointer"
                  >
                    <PhoneCall className="w-3 h-3" />
                    Voice Call
                  </button>
                  <button
                    onClick={handleTakeoverToggle}
                    disabled={busy}
                    className={`inline-flex items-center gap-1 text-[11px] font-medium px-2.5 py-1 rounded cursor-pointer ${
                      detail.conversation.human_takeover
                        ? 'bg-indigo-600 text-white hover:bg-indigo-500'
                        : 'bg-slate-900 text-white hover:bg-slate-700'
                    }`}
                  >
                    {detail.conversation.human_takeover ? <UserCheck className="w-3 h-3" /> : <Headphones className="w-3 h-3" />}
                    {detail.conversation.human_takeover ? 'Release to AI' : 'Take Over'}
                  </button>
                </div>
              </div>

              <div className="flex-1 chat-wallpaper overflow-y-auto p-4 space-y-2.5 max-h-[calc(100vh-305px)]">
                {detail.messages.map((m) => {
                  const isCust = m.role === 'customer'
                  const isOp = m.role === 'operator'
                  return (
                    <div key={m.id} className={`flex ${isCust ? 'justify-start' : 'justify-end'}`}>
                      <div
                        className={`max-w-[82%] rounded-xl px-3.5 py-2 text-sm shadow-xs ${
                          isCust
                            ? 'bg-white text-slate-900 rounded-tl-none'
                            : isOp
                              ? 'bg-indigo-600 text-white rounded-tr-none'
                              : 'bg-emerald-100 text-slate-900 rounded-tr-none border border-emerald-200'
                        }`}
                      >
                        <div className={`text-[10px] font-semibold mb-0.5 uppercase ${isOp ? 'text-indigo-200' : 'text-slate-500'}`}>
                          {isCust ? 'Customer' : isOp ? 'Ops Agent' : 'AI Assistant'}
                        </div>
                        <p className="whitespace-pre-wrap leading-relaxed">
                          {showMasked && m.masked_text ? m.masked_text : m.text}
                        </p>
                        <div className={`text-[10px] text-right mt-1 ${isOp ? 'text-indigo-200' : 'text-slate-400'}`}>
                          {fmtTime(m.created_at)}
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>

              {/* Composer */}
              <div className="p-3 bg-white border-t border-slate-200 space-y-2">
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-slate-500">Send as:</span>
                  <button
                    onClick={() => setReplyMode('customer')}
                    className={`px-2 py-0.5 rounded-full border cursor-pointer ${
                      replyMode === 'customer' ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-600 border-slate-300'
                    }`}
                  >
                    Customer (Simulate Chat)
                  </button>
                  <button
                    onClick={() => setReplyMode('operator')}
                    className={`px-2 py-0.5 rounded-full border cursor-pointer ${
                      replyMode === 'operator' ? 'bg-indigo-600 text-white border-indigo-600' : 'bg-white text-slate-600 border-slate-300'
                    }`}
                  >
                    Ops Human Reply
                  </button>
                </div>
                <div className="flex gap-2">
                  <input
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleSend()}
                    placeholder={
                      replyMode === 'customer'
                        ? 'Try: "Kal subah delivery karo", "STOP", or a full address with pincode...'
                        : 'Type operator message to customer...'
                    }
                    className="flex-1 px-3 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                  <button
                    onClick={handleSend}
                    disabled={busy || !chatInput.trim()}
                    className="inline-flex items-center gap-1.5 px-4 py-2 text-sm font-medium rounded-lg bg-emerald-600 text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                  >
                    <Send className="w-4 h-4" />
                    Send
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="flex-1 flex flex-col items-center justify-center gap-3 px-6 text-center text-sm text-slate-500">
              <p>
                No conversation loaded yet. Click <strong>Load Pilot NDRs</strong> above to load the pilot pack, then select a
                conversation to view messages and timeline.
              </p>
              <button
                type="button"
                onClick={handleSeedDemo}
                disabled={busy}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 transition cursor-pointer"
              >
                <Sparkles className="w-3.5 h-3.5" />
                {busy ? 'Loading pilot NDRs…' : 'Load Pilot NDRs'}
              </button>
            </div>
          )}
        </section>

        {/* Right Panel: Structured Outcome & Timeline */}
        <aside className="lg:col-span-3 bg-white flex flex-col min-h-0 overflow-y-auto max-h-[calc(100vh-145px)]">
          {detail ? (
            <div className="p-4 space-y-5">
              <div>
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">Outcome Summary</h2>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs space-y-1.5">
                  <div className="flex justify-between">
                    <span className="text-slate-500">Stage</span>
                    <span className="font-medium capitalize">{detail.conversation.stage}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Action</span>
                    <span className="font-medium">{detail.conversation.resolved_action || detail.conversation.pending_action?.action || '—'}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Language</span>
                    <span className="font-medium uppercase">{detail.conversation.detected_language || 'en'}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Reminder Sent</span>
                    <span className="font-medium">{detail.conversation.reminder_sent ? 'Yes (1/1)' : 'No (0/1)'}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Est. AI Cost</span>
                    <span className="font-medium">₹{(detail.conversation.estimated_cost_inr || 0).toFixed(4)}</span>
                  </div>
                  {detail.conversation.resolved_payload && (
                    <pre className="mt-2 p-2 rounded bg-white border border-slate-200 text-[10px] overflow-x-auto">
                      {JSON.stringify(detail.conversation.resolved_payload, null, 2)}
                    </pre>
                  )}
                </div>
              </div>

              {detail.voice_calls && detail.voice_calls.length > 0 && (
                <div>
                  <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">Outbound Voice Calls</h2>
                  <div className="space-y-2">
                    {detail.voice_calls.map((vc) => (
                      <div key={vc.id} className="rounded-lg border border-amber-200 bg-amber-50/70 p-2.5 text-xs space-y-1">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-amber-900">{vc.call_sid}</span>
                          <span className="text-[10px] uppercase font-medium px-1.5 py-0.5 rounded bg-white border border-amber-200 text-amber-800">
                            {vc.status}
                          </span>
                        </div>
                        <div className="text-[10px] text-amber-800">
                          {vc.provider} · {vc.language.toUpperCase()} · {fmtTime(vc.created_at)}
                        </div>
                        <p className="text-[11px] text-slate-700 leading-snug">{vc.script}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">Shipment Timeline</h2>
                <ol className="relative border-l border-slate-200 ml-2 space-y-3">
                  {detail.timeline.map((ev) => (
                    <li key={ev.id} className="ml-4">
                      <span className="absolute -left-1.5 mt-1 w-3 h-3 rounded-full bg-emerald-500 border-2 border-white" />
                      <div className="text-[10px] font-semibold uppercase text-slate-500">{ev.event_type}</div>
                      <div className="text-xs text-slate-800">{ev.summary}</div>
                      <div className="text-[10px] text-slate-400">{fmtTime(ev.created_at)}</div>
                    </li>
                  ))}
                </ol>
              </div>
            </div>
          ) : null}
        </aside>
      </main>
      )}
    </div>
  )
}

function KpiCard({
  label,
  value,
  sub,
  icon,
}: {
  label: string
  value: string | number
  sub?: string
  icon: React.ReactNode
}) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 flex items-start justify-between">
      <div>
        <div className="text-[11px] font-medium text-slate-500">{label}</div>
        <div className="text-lg font-bold text-slate-900 mt-0.5 leading-tight">{value}</div>
        {sub && <div className="text-[10px] text-slate-500 mt-0.5">{sub}</div>}
      </div>
      <div className="p-1.5 rounded-md bg-white border border-slate-200">{icon}</div>
    </div>
  )
}
