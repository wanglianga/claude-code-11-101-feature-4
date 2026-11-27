// SSR 渲染冒烟：用真实 /api/board 数据把所有视图渲染成 HTML，
// 捕获模板与 computed 中的运行时错误。不验证像素布局。
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createRouter, createMemoryHistory } from 'vue-router'

const res = await fetch(process.env.BOARD_URL || 'http://127.0.0.1:8000/api/board')
if (!res.ok) throw new Error('board fetch failed ' + res.status)
const board = await res.json()

const { boardStore, powerStore } = await import('../src/store.js')
boardStore.board = board
try {
  const pr = await fetch(process.env.BOARD_URL?.replace('/board', '/power/overview') || 'http://127.0.0.1:8000/api/power/overview')
  if (pr.ok) powerStore.overview = await pr.json()
} catch (e) { console.error('power overview fetch failed', e) }

const RoadDiagram = (await import('../src/components/RoadDiagram.vue')).default
const Login = (await import('../src/views/Login.vue')).default
const Dashboard = (await import('../src/views/Dashboard.vue')).default
const Permits = (await import('../src/views/Permits.vue')).default
const PermitDetail = (await import('../src/views/PermitDetail.vue')).default
const FieldBoard = (await import('../src/views/FieldBoard.vue')).default
const CrewBoard = (await import('../src/views/CrewBoard.vue')).default
const ReviewBoard = (await import('../src/views/ReviewBoard.vue')).default
const Simulator = (await import('../src/views/Simulator.vue')).default
const PowerBoard = (await import('../src/views/PowerBoard.vue')).default

async function renderView(View, path = '/') {
  const app = createSSRApp({ render: () => h(View) })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: View },
      { path: '/permits/:id', component: View },
    ],
  })
  app.use(router)
  await router.push(path)
  await router.isReady()
  const html = await renderToString(app)
  if (!html || html.length < 50) throw new Error('render too short: ' + html.length)
  return html
}

let failures = 0
function check(name, cond) {
  if (cond) console.log('  ✓ ' + name)
  else { failures++; console.error('  ✗ ' + name) }
}

const svg = await renderToString(createSSRApp({ render: () => h(RoadDiagram, { board }) }))
check('RoadDiagram 渲染出 SVG', svg.includes('<svg'))
check('路段图含原子控制区段区块', svg.includes('原子控制区段') || svg.includes('控制组织范围'))
check('路段图含入口名称', svg.includes('石门坳') || svg.includes('入口'))
const sharedZones = (board.zones || []).filter((z) => z.shared && z.status === 'active')
if (sharedZones.length) {
  check('存在共享段时路段图含引用计数', svg.includes(`×${sharedZones[0].ref_count}引用`) || svg.includes('引用'))
} else {
  check('无共享段时仍渲染区段/图例', svg.includes('已解除区段') || svg.includes('共享防护') || (board.zones || []).length === 0)
}

const detailPermit = (board.permits || []).find((p) => p.current_revision > 0) || (board.permits || [])[0]
const detailPath = detailPermit ? `/permits/${detailPermit.id}` : '/permits/1'

for (const [name, View, path] of [
  ['Login', Login, '/login'],
  ['Dashboard', Dashboard, '/'],
  ['Permits', Permits, '/'],
  [`PermitDetail(${detailPermit?.code || 'A'})`, PermitDetail, detailPath],
  ['FieldBoard', FieldBoard, '/'],
  ['CrewBoard', CrewBoard, '/'],
  ['ReviewBoard', ReviewBoard, '/'],
  ['Simulator', Simulator, '/'],
  ['PowerBoard', PowerBoard, '/'],
]) {
  try {
    const html = await renderView(View, path)
    check(`${name} SSR 渲染成功 (${html.length} chars)`, html.length > 200)
  } catch (e) {
    failures++
    console.error(`  ✗ ${name} 渲染失败:`, e)
  }
}

if (failures) { console.error(`SSR_SMOKE_FAIL: ${failures}`); process.exit(1) }
console.log('SSR_SMOKE_OK')
