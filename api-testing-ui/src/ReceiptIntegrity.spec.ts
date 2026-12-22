// @vitest-environment jsdom
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useContextStore } from './stores/context'
import { useExecutionsStore } from './stores/executions'
import { useNotificationsStore } from './stores/notifications'
import { useLoadTestingStore } from './stores/loadTesting'
import { executionSourceScope } from './utils/executionPresentation'
import { apiClient } from './api/client'
import type { ExecutionView, LoadRun } from './api/contracts'
import ReportsView from './views/ReportsView.vue'
import RunsView from './views/RunsView.vue'
import LoadReportsView from './views/LoadReportsView.vue'
import LoadRunConsole from './components/LoadRunConsole.vue'
import ExecutionDetailDrawer from './components/ExecutionDetailDrawer.vue'

const execution: ExecutionView = {
  id:'run', project_id:'p', state:'DONE', execution_type:'regression', source_revision_id:'s',
  environment_revision_id:'e', environment_name:'QA', case_statuses:Array(9).fill('FAILED'),
  cancellation_requested:false, summary:{total:9, failed:9}, created_at:'',started_at:null, finished_at:null,
  case_results:Array.from({length:9}, (_,n)=>({
    execution_case_id:'case-'+(n+1),case_version_id:'version-'+n,endpoint_id:'endpoint-'+n,case_name:'问题-'+(n+1),
    method:'GET',path:'/items/'+n,endpoint_summary:'',duration_ms:20,status:'FAILED',
    failure_category:'product_assertion',sanitized_result:{},evidence_loaded:false,
  })),
}
const queued = {id:'latest',project_id:'p',state:'queued',verdict:null,configuration:{scenario:{name:'预检记录'}},summary:{}} as unknown as LoadRun

async function page(query: Record<string,string|string[]>={}, View:typeof ReportsView|typeof LoadReportsView|typeof RunsView=ReportsView) {
  const router=createRouter({history:createMemoryHistory(),routes:[{path:'/',component:View}]})
  await router.push({path:'/',query})
  const app=mount(View,{global:{plugins:[router],stubs:{FailureAnalysisPanel:true}}})
  await flushPromises()
  return {app,router}
}

beforeEach(()=>{
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  const context=useContextStore()
  context.projectId='p'
  vi.spyOn(context,'loadSavedContext').mockResolvedValue()
  vi.spyOn(context,'loadOptions').mockResolvedValue()
  vi.spyOn(useNotificationsStore(),'loadFeishu').mockResolvedValue()
  const store=useExecutionsStore()
  store.executions=[execution]
  vi.spyOn(store,'load').mockResolvedValue()
  vi.spyOn(store,'loadExecution').mockResolvedValue(execution)
  vi.spyOn(store,'loadExecutionCase').mockImplementation(async (_,id)=>execution.case_results.find(c=>c.execution_case_id===id)!)
})

describe('exact case selection across the workbench',()=>{
  it('opens failed case nine in the preview and the full diagnostic',async()=>{
    const {app}=await page({executionId:'run',executionCaseId:'case-9'})
    expect(app.get('.report-detail-evidence article').text()).toContain('问题-9')
    await app.get('[data-testid="report-open-diagnostic"]').trigger('click')
    await flushPromises()
    const load=useExecutionsStore().loadExecutionCase
    expect(load).toHaveBeenCalledWith('run','case-9')
    expect(load).not.toHaveBeenCalledWith('run','case-1')
    app.unmount()
  })
  it.each([{id:'missing'},{id:''},{id:['case-2','case-3']}])('does not substitute evidence when a case link is invalid (%j)',async ({id})=>{
    const {app}=await page({executionId:'run',executionCaseId:id})
    expect(app.get('.report-detail-evidence').text()).toContain('未找到指定用例')
    expect(app.find('.report-detail-evidence article').exists()).toBe(false)
    expect(useExecutionsStore().loadExecutionCase).not.toHaveBeenCalled()
    app.unmount()
  })
  it('retains explicit missing selection after refreshing a drawer',async()=>{
    const app=mount(ExecutionDetailDrawer,{props:{execution,initialCaseId:'missing'},global:{stubs:{FailureAnalysisPanel:true}}})
    await app.setProps({execution:{...execution,case_results:execution.case_results.slice()}})
    expect(app.emitted('loadEvidence')).toBeUndefined()
    expect(app.text()).toContain('未找到指定用例')
    app.unmount()
  })
  it('rejects a different case returned by the evidence service',async()=>{
    vi.mocked(useExecutionsStore().loadExecutionCase).mockRestore()
    vi.spyOn(apiClient,'get').mockResolvedValue({data:{case_result:execution.case_results[0]}} as never)
    await expect(useExecutionsStore().loadExecutionCase('run','case-9')).rejects.toThrow()
  })
  it('preserves the requested case on a run deep link',async()=>{
    const store=useExecutionsStore()
    vi.spyOn(store,'select').mockImplementation(async()=>{store.active=execution})
    const {app}=await page({executionId:'run',executionCaseId:'case-9'},RunsView)
    expect(app.get('[data-testid="practice-case-id"]').text()).toBe('case-9')
    expect(store.loadExecutionCase).not.toHaveBeenCalledWith('run','case-1')
    app.unmount()
  })
  it('does not treat an online debug source as formal evidence',()=>{
    expect(executionSourceScope({...execution,execution_source:'online_debug'})).toBe('debug')
    expect(executionSourceScope({...execution,execution_type:'debug',execution_source:'scheduled_job'})).toBe('debug')
  })
})

describe('load report entry',()=>{
  it.each(['queued','draft','preflighting','stopping'] as const)('no stop control for %s',state=>{
    const app=mount(LoadRunConsole,{props:{run:{...queued,state},events:[],connectionState:'idle'}})
    expect(app.find('[data-testid="load-stop"]').exists()).toBe(false)
    app.unmount()
  })
  it('does not apply one stop confirmation to another task',async()=>{
    const app=mount(LoadRunConsole,{props:{run:{...queued,state:'running'},events:[],connectionState:'open'}})
    await app.get('[data-testid="load-stop"]').trigger('click')
    await app.setProps({run:{...queued,state:'running',id:'other'}})
    expect(app.find('[data-testid="load-stop-confirm"]').exists()).toBe(false)
    app.unmount()
  })
  it.each([true,false])('respects explicit selection and otherwise prioritizes a result, linked=%s',async linked=>{
    const store=useLoadTestingStore()
    const result={...queued,id:'done',state:'finished' as const,verdict:'passed' as const}
    store.runs=[queued,{...queued,id:'failed',state:'failed',verdict:'inconclusive',summary:{preflight:{passed:false}}},result]
    vi.spyOn(store,'loadRuns').mockResolvedValue(store.runs)
    const opened=vi.spyOn(store,'loadRun').mockImplementation(async id=>store.runs.find(r=>r.id===id)!)
    vi.spyOn(store,'connectRunEvents').mockResolvedValue()
    vi.spyOn(store,'loadReport').mockImplementation(()=>new Promise(()=>{}))
    vi.spyOn(store,'loadAiAnalysis').mockResolvedValue(null)
    const {app}=await page(linked?{run_id:'latest'}:{},LoadReportsView)
    expect(opened).toHaveBeenCalledWith(linked?'latest':'done')
    if (linked) {
      expect(app.text()).toContain('尚未启动压测')
      expect(store.connectRunEvents).not.toHaveBeenCalled()
    }
    app.unmount()
  })
})
