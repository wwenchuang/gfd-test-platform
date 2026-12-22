// @vitest-environment jsdom
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.vue'
import ReportsView from './views/ReportsView.vue'
import type { ExecutionView } from './api/contracts'
import { useContextStore } from './stores/context'
import { useExecutionsStore } from './stores/executions'
import { useNotificationsStore } from './stores/notifications'

const executionId = '12abcdef-1111-4444-bbbb-123456789abc'
const query = { executionId, executionCaseId:'case-341', trace_run:executionId, from_trace:'r:foo:101:234', trace_area:'issues' }
const makeReport = (id:string, type:ExecutionView['execution_type']='regression'):ExecutionView => ({
  id, project_id:'p1', execution_type:type, state:'DONE', created_at:'2026-12-01',
  environment_name:id, summary:{ total:1, passed:1 },case_results:[],case_statuses:['PASSED'],
  source_revision_id:'s', environment_revision_id:'e', cancellation_requested:false, started_at:null, finished_at:null,
})
async function start(path:string, params:Record<string,string|string[]> = query) {
  const router=createRouter({history:createMemoryHistory(),routes:['/runs','/reports','/tasks','/scheduled-jobs','/','/baselines','/settings','/assets','/cases','/load-runs','/load-analysis','/load-reports','/load-schedules','/load-agents','/load-scenarios'].map(url=>({path:url,component:url==='/reports'?ReportsView:{template:'<div />'}}))})
  await router.push({path,query:params})
  const app=mount(App,{global:{plugins:[router]}})
  await flushPromises()
  return {router,app}
}

describe('workbench execution report links',()=>{
  beforeEach(()=>{
    setActivePinia(createPinia())
    const context=useContextStore()
    context.projectId='p1'
    vi.spyOn(context,'loadOptions').mockResolvedValue()
    vi.spyOn(context,'loadSavedContext').mockResolvedValue()
    vi.spyOn(useNotificationsStore(),'loadFeishu').mockResolvedValue()
    vi.spyOn(useExecutionsStore(),'load').mockResolvedValue()
    useExecutionsStore().executions=[makeReport('other')]
  })

  it('preserves the exact execution and validated return route between record and report',async()=>{
    const {app,router}=await start('/runs')
    const back='/task-manager.html?workbench_view=issues&trace=r%3Afoo%3A101%3A234&trace_run='+executionId
    expect(app.get('.rail-brand-row a').attributes('href')).toBe(back)
    expect(app.get('.mobile-app-bar a').attributes('href')).toBe(back)
    await app.get('a[aria-label="前往测试报告"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual(query)
    expect(app.get('.rail-brand-row a').attributes('href')).toBe(back)
    await app.get('a[aria-label="前往执行记录"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual(query)
    app.unmount()
  })

  it('clears the case and inherited trace when switching to a different report',async()=>{
    const {app,router}=await start('/reports')
    await app.get('[data-testid="report-history-row"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({executionId:'other'})
    app.unmount()
  })

  it('rejects duplicate, abusive and mismatched return contexts',async()=>{
    for(const patch of [{trace_run:'other'},{trace_run:'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'},{trace_area:'//external'},{from_trace:'r:a:1:2&next=x'},{from_trace:['a:ok','a:ok']}]){
      const {app}=await start('/runs',{...query,...patch})
      expect(app.get('.rail-brand-row a').attributes('href')).toBe('/task-manager.html?workbench_view=home')
      app.unmount()
    }
  })

  it('never substitutes another result or its send/archive actions for a missing link',async()=>{
    const {app}=await start('/reports')
    expect(app.find('.report-detail-hero').exists()).toBe(false)
    expect(app.find('[data-testid="report-feishu-action"]').exists()).toBe(false)
    expect(app.find('.report-detail-panel .danger-command').exists()).toBe(false)
    expect(app.get('.report-detail-panel').text()).toContain('没有找到指定报告')
    expect(app.get('.report-detail-panel a').attributes('href')).toContain(executionId)
    app.unmount()
  })

  it('keeps an older selected execution without counting it in the recent report overview',async()=>{
    useExecutionsStore().active=makeReport(executionId)
    const {app}=await start('/reports')
    expect(app.get('.report-detail-hero').text()).toContain(executionId)
    expect(app.get('.report-detail-panel').text()).toContain('不计入')
    expect(app.get('[data-testid="report-dashboard-total"]').text()).toBe('1 次执行')
    app.unmount()
  })

  it('ignores an active execution from a different project',async()=>{
    useExecutionsStore().active=makeReport(executionId)
    const {app}=await start('/reports',{projectId:'another',executionId})
    expect(app.find('.report-detail-hero').exists()).toBe(false)
    app.unmount()
  })

  it('opens the linked debug result even if formal regressions exist',async()=>{
    useExecutionsStore().executions.push(makeReport(executionId,'debug'))
    const {app}=await start('/reports',{execution_id:executionId})
    expect(app.get('.report-detail-hero').text()).toContain(executionId)
    expect(app.get('[data-testid="report-source-debug"]').attributes('aria-pressed')).toBe('true')
    await app.get('[data-testid="report-source-formal"]').trigger('click')
    expect(app.find('.report-detail-hero').exists()).toBe(false)
    expect(app.find('[data-testid="report-feishu-action"]').exists()).toBe(false)
    app.unmount()
  })
})
