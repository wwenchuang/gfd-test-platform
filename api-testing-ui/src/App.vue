<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { useRoute } from 'vue-router'
import { reportLinks } from './utils/reportLinks'
import { ArrowLeft, ArrowRight, Activity, Boxes, CalendarClock, ChartLine, ClipboardList, FileCode2, FlaskConical, Gauge, History, ListChecks, Menu, Server, Settings2, ShieldCheck, X } from 'lucide-vue-next'
import { apiTestingHasPermission } from './utils/authRedirect'

const navigationSections = computed(() => [
  {
    id: 'design',
    label: '设计准备',
    items: [
      { to: '/', label: '工作台', icon: FlaskConical },
      { to: '/assets', label: '接口资产', icon: FileCode2 },
      { to: '/cases', label: '用例管理', icon: ClipboardList, testId: 'nav-cases' },
    ],
  },
  {
    id: 'regression',
    label: '回归编排',
    items: [
      { to: '/tasks', label: '任务管理', icon: ListChecks, testId: 'nav-tasks' },
      { to: '/baselines', label: '基线用例', icon: ShieldCheck },
      { to: '/scheduled-jobs', label: '定时任务', icon: CalendarClock },
    ],
  },
  {
    id: 'results',
    label: '结果分析',
    items: [
      { to: '/runs', label: '执行记录', icon: History },
      { to: '/reports', label: '测试报告', icon: Boxes },
    ],
  },
  ...(apiTestingHasPermission('api.loadtest.view') ? [{
    id: 'load-testing',
    label: '性能测试',
    items: [
      { to: '/load-scenarios', label: '性能场景', icon: Gauge },
      { to: '/load-runs', label: '压测执行', icon: Activity },
      { to: '/load-reports', label: '性能报告', icon: ChartLine },
      { to: '/load-schedules', label: '性能定时计划', icon: CalendarClock },
      { to: '/load-analysis', label: '性能分析', icon: ChartLine },
      { to: '/load-agents', label: '压测节点', icon: Server },
    ],
  }] : []),
  {
    id: 'settings',
    label: '项目配置',
    items: [
      { to: '/settings', label: '环境配置', icon: Settings2 },
    ],
  },
])

const route = useRoute()
const pairedPage = computed(() => route.path === '/runs' ? '/reports' : route.path === '/reports' ? '/runs' : '')
const links = computed(() => pairedPage.value ? reportLinks(route.query) : null)
const workbench = computed(() => links.value?.back || { href: '/task-manager.html?workbench_view=home', label: '返回工作台' })
function navigationTarget(path: string) {
  if (links.value && path === pairedPage.value) return { path, query: links.value.query }
  return path
}
const related: Record<string, string[]> = {
  '/': ['/cases', '/runs'], '/assets': ['/cases'], '/cases': ['/assets', '/tasks'],
  '/tasks': ['/scheduled-jobs', '/runs'], '/baselines': ['/scheduled-jobs', '/runs'],
  '/scheduled-jobs': ['/tasks', '/runs'], '/runs': ['/scheduled-jobs', '/reports'],
  '/reports': ['/runs'], '/settings': ['/assets'],
  '/load-scenarios': ['/load-runs'], '/load-runs': ['/load-scenarios', '/load-reports'],
  '/load-reports': ['/load-runs', '/load-analysis'], '/load-analysis': ['/load-reports'],
  '/load-schedules': ['/load-scenarios', '/load-runs'], '/load-agents': ['/load-runs'],
}
const currentSection = computed(() => navigationSections.value.find(s => s.items.some(item => item.to === route.path)))
const relatedPages = computed(() => navigationSections.value.flatMap(s => s.items)
  .filter(item => related[route.path]?.includes(item.to)))
const mobileNavigationOpen = ref(false)
const navigationToggle = ref<HTMLButtonElement | null>(null)
const navigationClose = ref<HTMLButtonElement | null>(null)
const currentPageLabel = computed(() => navigationSections
  .value
  .flatMap(section => section.items)
  .find(item => item.to === route.path)?.label || 'API 测试')

async function openNavigation(): Promise<void> {
  mobileNavigationOpen.value = true
  await nextTick()
  navigationClose.value?.focus()
}

async function closeNavigation(): Promise<void> {
  mobileNavigationOpen.value = false
  await nextTick()
  navigationToggle.value?.focus()
}
</script>

<template>
  <div class="app-shell">
    <header class="mobile-app-bar">
      <button
        ref="navigationToggle"
        data-testid="mobile-nav-toggle"
        class="mobile-nav-toggle"
        type="button"
        aria-label="打开导航"
        :aria-expanded="mobileNavigationOpen"
        aria-controls="api-testing-navigation"
        @click="openNavigation"
      ><Menu :size="20" /></button>
      <strong>{{ currentPageLabel }}</strong>
      <a :href="workbench.href" :aria-label="workbench.label" :title="workbench.label"><ArrowLeft :size="20" /></a>
    </header>
    <button v-if="mobileNavigationOpen" class="mobile-nav-backdrop" type="button" aria-label="关闭导航" @click="closeNavigation" />
    <aside id="api-testing-navigation" :class="['side-rail', { 'mobile-open': mobileNavigationOpen }]" aria-label="API 测试导航" @keydown.esc.stop="closeNavigation">
      <div class="rail-brand-row">
      <a class="brand" :href="workbench.href" :title="workbench.label"><ArrowLeft :size="17" />{{ workbench.label }}</a>
        <button ref="navigationClose" class="mobile-nav-close" type="button" aria-label="关闭导航" @click="closeNavigation"><X :size="19" /></button>
      </div>
      <nav class="rail-nav" aria-label="API 测试功能">
        <section
          v-for="section in navigationSections"
          :key="section.id"
          class="rail-section"
          :data-testid="`nav-section-${section.id}`"
        >
          <h2 class="rail-section-label">{{ section.label }}</h2>
          <RouterLink v-for="item in section.items" :key="item.to" :to="navigationTarget(item.to)" class="rail-link" :title="item.label" :data-testid="item.testId" @click="closeNavigation">
            <component :is="item.icon" :size="18" stroke-width="1.8" />
            <span>{{ item.label }}</span>
          </RouterLink>
        </section>
      </nav>
    </aside>
    <main class="main-content">
      <div v-if="currentSection" class="api-route-bar">
        <div>API 测试 <span aria-hidden="true">/</span> {{ currentSection.label }}</div>
        <nav aria-label="相关页面">
          <RouterLink v-for="item in relatedPages" :key="item.to" :to="navigationTarget(item.to)" :aria-label="'前往' + item.label">
            {{ item.label }} <ArrowRight aria-hidden="true" :size="14" />
          </RouterLink>
        </nav>
      </div>
      <RouterView />
    </main>
  </div>
</template>
