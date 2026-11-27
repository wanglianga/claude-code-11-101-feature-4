import { reactive } from 'vue'
import api from './api.js'

export const session = reactive({
  token: localStorage.getItem('h101_token') || '',
  user: JSON.parse(localStorage.getItem('h101_user') || 'null'),
})

export function setAuth(token, user) {
  session.token = token
  session.user = user
  localStorage.setItem('h101_token', token)
  localStorage.setItem('h101_user', JSON.stringify(user))
}

export function logout() {
  session.token = ''
  session.user = null
  localStorage.removeItem('h101_token')
  localStorage.removeItem('h101_user')
}

export const boardStore = reactive({
  board: null,
  loading: false,
  lastAt: null,
  timer: null,
})

export async function refreshBoard(silent = true) {
  if (!silent) boardStore.loading = true
  try {
    const { data } = await api.get('/api/board')
    boardStore.board = data
    boardStore.lastAt = new Date()
  } finally {
    boardStore.loading = false
  }
}

export function startPolling() {
  stopPolling()
  refreshBoard()
  boardStore.timer = setInterval(() => refreshBoard(), 2500)
}

export function stopPolling() {
  if (boardStore.timer) clearInterval(boardStore.timer)
  boardStore.timer = null
}

// 夜间临时供电态势（详情较看板大，单独缓存；SSR 冒烟可直接注入）
export const powerStore = reactive({ overview: null, lastAt: null })

export async function refreshPower() {
  const { data } = await api.get('/api/power/overview')
  powerStore.overview = data
  powerStore.lastAt = new Date()
  return data
}

export const STATUS_COLORS = {
  draft: '#64748b',
  submitted: '#d97706',
  approved: '#2563eb',
  active: '#dc2626',
  withdrawn: '#7c3aed',
  opened: '#16a34a',
  rejected: '#475569',
  revoked: '#991b1b',
}

export const CATEGORY_LABEL = {
  warning: '警示',
  isolation: '隔离',
  entrance_notice: '入口告知',
}
