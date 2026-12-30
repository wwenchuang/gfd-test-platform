const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

const origin = 'http://127.0.0.1';
const root = path.resolve(__dirname, '..');

async function open(t, {width = 1280, search = '', configure = true, waiting = false, versionResponses, dailyChecks, versionReport, qaReport, qaDetails, progressResult, pendingDesign, coverageReview, materialRefresh, prdSync, finishReview = false, buildWorkflow, homeTests, schedules = [], scheduleCalls, scheduledReport, access, initialWorkflow = 'ai_practice'} = {}) {
  const job = {id: 'd'.repeat(64), status: 'awaiting_materials', updated_at: 1796191200,
    title: '线盒色号筛选', materials: [{source: 'prd', status: 'blocked', reason: 'prd_document_out_of_scope'}]};
  let versionReads = 0, prdSyncConfirmed = false, refreshQueued = false;
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({viewport: {width, height: 920}});
  page.setDefaultTimeout(4000);
  await page.addInitScript(workflow => {
    sessionStorage.setItem('sessionToken', 'layout-test');
    sessionStorage.setItem('midscene_active_workflow', workflow);
  }, initialWorkflow);
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/task-manager.html' || /^\/(css|js|assets)\//.test(url.pathname)) {
      return route.fulfill({path: path.join(root, url.pathname)});
    }
    if(scheduledReport && /^\/api\/ui-executions\/uib_[a-f0-9]{32}\/report$/.test(url.pathname)){
      return route.fulfill({json:scheduledReport(route.request().method(),url.pathname)});
    }
    if (url.pathname === '/api/ui-schedules') {
      scheduleCalls?.push(route.request().method());
      return route.fulfill({json: {ok: true, schedules}});
    }
    if (url.pathname === '/api/auth/me') {
      const permissions = access || ['api.view', 'ui.view', ...(configure ? ['platform.configure', 'ui.execute'] : [])];
      return route.fulfill({json: {ok: true, user: 'reader', profile: {
        user_id: 'reader', username: 'reader', permissions, scope: {ui_apps: '*'},
      }}});
    }
    if (url.pathname === '/api/ui-executions/availability') return route.fulfill({json: {ok: true, enabled: true}});
    if (url.pathname === '/api/api-testing/v1/patrol/status') return route.fulfill({json: {data: {items: [{
      job_name:'家用业务每日回归', state:'completed', case_count:351, summary:'通过 351，失败 0，异常 0，跳过 0，取消 0',
      expected_at:'2026-12-03T08:00:00+08:00', checked_at:'2026-12-03T13:53:01+08:00', inspected_at:'2026-12-03T08:05:31+08:00',
    }]}}});
    if (url.pathname === '/api/platform/requirement-design/my-versions') {
      if (versionResponses) {
        const versions = versionResponses[Math.min(versionReads++, versionResponses.length - 1)];
        return route.fulfill({json: {ok: true, status: 'ready', checked_at:1797225720000, daily_design:dailyChecks, versions}});
      }
      const requirement = {
        id: '101', title: '线盒色号筛选', status: 'todo', current_nodes: ['测试冒烟'], command_configured: true,
        link: 'https://project.feishu.cn/example/story/detail/101',
        steps: [{label: '测试用例设计', status: 'done', phase: 'design', mine: true},
                {label: '测试冒烟', status: 'todo', phase: 'smoke', mine: true}],
        agiletc_url: 'http://qa-agiletc.gongfudou.com/caseManager/3/10/undefined/0',
        runs: [{platform: 'ios', version: '2.0.6', build: '235', installed: true,
                batches: {smoke: {id: 'uib_' + 'b'.repeat(32), status: 'passed'}}}],
      };
      if (waiting) requirement.commands = {run_tests: job};
      return route.fulfill({json: {ok: true, status: 'ready', versions: [
        {project: 'example', id: '23', title: '智小白3D-V2.0.6', status: 'in_progress',
         updated_at: 1796191200000, requirements: [requirement,
           {id: '102', title: '已完成需求', status: 'done'}]},
        {project: 'example', id: '22', title: '智小白3D-V2.0.5', status: 'done',
         updated_at: 1796104800000, requirements: [{id: '103', title: '上一个版本需求', status: 'done'}]},
      ]}});
    }
    if (url.pathname === '/api/platform/requirement-design/command/confirm-prd-only' && pendingDesign) {
      assert.equal(route.request().method(), 'POST');
      assert.deepEqual(route.request().postDataJSON(), {id: pendingDesign.id, revision: pendingDesign.confirmation_revision});
      return route.fulfill({json: {ok: true, ...pendingDesign, prd_only_revision: pendingDesign.confirmation_revision}});
    }
    if (url.pathname === '/api/platform/requirement-design/command/confirm-prd-sync' && prdSync) {
      assert.equal(route.request().method(), 'POST');
      assert.equal(prdSyncConfirmed, false);
      assert.deepEqual(route.request().postDataJSON(), {id: prdSync.id, revision: prdSync.prd_sync_confirmation_revision,
        ...(finishReview ? {finish_review: true} : {})});
      prdSyncConfirmed = true;
      return route.fulfill({json: {ok: true, ...prdSync, status: 'prd_only_sync_queued'}});
    }
    if (url.pathname === '/api/platform/requirement-design/command/refresh-materials' && materialRefresh) {
      assert.equal(route.request().method(), 'POST');
      assert.deepEqual(route.request().postDataJSON(), {id: pendingDesign.id});
      refreshQueued = true;
      return route.fulfill({json: {ok:true, ...pendingDesign, material_refresh:{id:'refresh',status:'queued'}}});
    }
    if (url.pathname === '/api/platform/requirement-design/command/coverage-review' && coverageReview) {
      assert.equal(route.request().method(), 'POST');
      return route.fulfill({json: {ok: true, ...coverageReview(route.request().postDataJSON())}});
    }
    if (url.pathname === '/api/platform/requirement-design/command') {
      if (versionReport) {
        assert.equal(route.request().method(), 'POST');
        const linkedVersion = new URLSearchParams(search).get('version_report');
        assert.deepEqual(route.request().postDataJSON(), {command: '生成版本测试报告：' + linkedVersion});
        return route.fulfill({json: {ok: true, status: 'version_report_ready', version_report: versionReport}});
      }
      if (prdSync) {
        assert.equal(route.request().method(), 'GET');
        assert.equal(url.searchParams.get('id'), prdSync.id);
        return route.fulfill({json: {ok: true, ...prdSync,
          status: prdSyncConfirmed ? 'prd_sync_waiting_node' : prdSync.status}});
      }
      if (pendingDesign) {
        assert.equal(route.request().method(), 'GET');
        assert.equal(url.searchParams.get('id'), pendingDesign.id);
        return route.fulfill({json: {ok: true, ...pendingDesign,
          ...(refreshQueued ? {material_refresh: materialRefresh} : {})}});
      }
      if (progressResult) {
        assert.equal(route.request().method(), 'POST');
        assert.deepEqual(route.request().postDataJSON(), {command: '多色线盒测到哪了，下一步做什么'});
        return route.fulfill({json: {ok: true, ...progressResult}});
      }
      if (qaReport) {
        assert.equal(route.request().method(), 'GET');
        assert.equal(url.searchParams.get('id'), qaReport.id);
        return route.fulfill({json: {ok: true, ...qaReport}});
      }
      if (waiting) {
        assert.equal(route.request().method(), 'GET');
        assert.equal(url.searchParams.get('id'), job.id);
        return route.fulfill({json: {ok: true, ...job}});
      }
      const body = route.request().postDataJSON();
      assert.equal(body.command, '帮我测一下多色线盒');
      return route.fulfill({json: body.preview
        ? {ok: true, preview: true, title: '多色线盒检索优化', status: 'prepare_and_run',
           nodes: ['测试冒烟'], intent: 'run_tests', platforms: ['android', 'ios']}
        : {ok: true, title: '多色线盒检索优化', status: 'smoke_already_completed'}});

    }
    if (url.pathname === '/api/platform/requirement-design/command/qa-report-details' && qaDetails) {
      assert.equal(route.request().method(), 'POST');
      return route.fulfill({json: {ok: true, ...qaDetails(route.request().postDataJSON())}});
    }
    if (url.pathname === '/api/agent-runs') {
      return route.fulfill({json: {ok: true, runs: [
        {runId: 'test-history', target: '拼图执行记录', status: 'FAILED', currentStep: 'RUN_TEST',
          mode: 'AUTO_SAFE', createdAt: 1796191200000, steps: []},
      ]}});
    }
    if (url.pathname === '/api/ui-executions/uib_' + 'a'.repeat(32)) {
      return route.fulfill({json: {ok: true, batch: {ui_batch_id: 'uib_' + 'a'.repeat(32),
        status: 'passed', report_status: 'not_requested', execution_settled: true, case_attempts: []}}});
    }
    if (url.pathname === '/api/platform/requirement-design/intake/mobile-builds') {
      assert.equal(route.request().method(), 'GET');
      return route.fulfill({json: {ok: true, workflow: buildWorkflow ?? {channels: [], builds: [
        {message_id: 'om_sample', platform: 'android', version: '2.0.6', build: '524', code: '59',
          created: 1796191200000, can_verify: true, branch: 'feature/示例', release_note: '拼图入口'},
      ]}}});
    }
    if (url.pathname === '/api/platform/requirement-design/intake/mobile-builds/device-preflight') {
      return route.fulfill({json: {ok: true, preflight: {checked_at: 1796191200, devices: [
        {name: 'iPhone 13', target_code: 'runner_offline', target_label: '所选执行器已离线', sonic_label: 'Sonic 确认空闲'},
      ]}}});
    }
    if (url.pathname === '/api/ui-executions') return route.fulfill({json: {ok: true, items: homeTests ?? [{
      ui_batch_id: 'uib_' + 'a'.repeat(32), case_names: ['多色线盒检索优化'], case_count: 1,
      status: 'passed', execution_settled: true, created_ns: 1796191200000000000,
      devices: [{name: 'iPhone 13'}],
    }]}});
    return route.fulfill({json: {ok: true, items: [], runs: [], reports: [], groups: [], modules: [], apps: [], sources: []}});
  });
  await page.goto(origin + '/task-manager.html' + search);
  await page.locator('[data-practice-workbench][data-workbench-view]').waitFor();
  const nav = page.getByRole('navigation', {name: width <= 900 ? '工作台栏目' : '平台导航'});
  await nav.waitFor();
  return {page, nav};
}

test('overview prioritizes the command, keeps input between views and shows its live reply', async t => {
  const {page, nav} = await open(t);
  const command = page.getByRole('textbox', {name: '输入需求测试指令'});
  await command.waitFor();
  assert.equal(await page.getByRole('heading', {name: '工作台登记记录'}).isVisible(), false);
  assert.equal(await page.getByText('服务日志巡检').isVisible(), false);
  await page.getByRole('button', {name: '执行需求测试'}).click();
  assert.equal(await command.inputValue(), '帮我测一下');
  await command.fill('帮我测一下多色线盒');
  await nav.getByRole('button', {name: '需求与发版'}).click();
  await page.getByRole('heading', {name: '我的版本'}).waitFor();
  assert.equal(await page.getByRole('heading', {name: '工作台登记记录'}).isVisible(), true);
  assert.equal(await command.isVisible(), false);
  await nav.getByRole('button', {name: '我的工作台'}).click();
  assert.equal(await command.inputValue(), '帮我测一下多色线盒');
  await page.getByRole('button', {name: '预览计划'}).click();
  await page.getByText('预览 · 多色线盒检索优化 · 测试冒烟 · 已到冒烟阶段', {exact: true}).waitFor();
  await page.getByText('计划平台：Android、iOS',{exact:true}).waitFor();
  await page.getByRole('button', {name: '提交指令'}).click();
  await page.getByText('多色线盒检索优化 · 飞书冒烟节点已结束，平台执行情况待核对', {exact: true}).waitFor();
  if (process.env.WORKBENCH_LAYOUT_PREVIEW) await page.screenshot({path: process.env.WORKBENCH_LAYOUT_PREVIEW});
  await nav.getByRole('button', {name: '测试报告'}).click();
  await page.getByRole('heading', {name: '最近真机测试结果'}).waitFor();
  assert.equal(await page.getByRole('link', {name: '全部接口报告'}).getAttribute('href'), '/api-test/#/reports');
  assert.equal(await command.isVisible(), false);
  await nav.getByRole('button', {name: '更多工具'}).click();
  await page.getByText('服务日志巡检').waitFor();
  await page.getByRole('heading', {name: '工作台登记记录'}).waitFor();
});

test('version report shows Android results, iOS gaps and links to original evidence', async t => {
  const id = 'uib_' + 'a'.repeat(32);
  const missing = {verified: 0, missing: 1, unverified: 0, incomplete: 0};
  const versionReport = {
    title: '智小白3D-V2.0.6', case_count: 1, defects: {status:'ready', count:0},
    conclusion: {verdict:'待确认', title:'测试完成', note:'已核对飞书节点', pending:['iOS 缺证据']},
    requirements: [{id:'7', title:'真实需求', cases:{status:'ready', count:1}, acceptance:{stage:'验收完成'}}],
    execution: {
      target:'2.0.6',
      summary:{android:{smoke:{...missing, verified:1, missing:0, case_counts:{
        passed:1, failed:0, blocked:0, not_run:0, incomplete:0}}, regression:missing}, ios:{smoke:missing, regression:missing}},
      coverage:{7:{android:{version:'2.0.6', build:'528', references:[], phases:{
        smoke:{id, status:'passed', settled:true, archived:true}, regression:{status:'missing'}}},
        ios:{phases:{smoke:{status:'missing'}, regression:{status:'missing'}}, references:[]}}},
    },
  };
  const url = 'https://project.feishu.cn/example/version/detail/7179594649';
  const {page} = await open(t, {width:390, versionReport, search:'?workbench_view=home&version_report=' + encodeURIComponent(url)});
  const section = page.locator('section').filter({has:page.getByRole('heading', {name:'Android 与 iOS 实测结果'})}).last();
  await section.getByRole('listitem').filter({hasText:'冒烟 · 1 项需求有批次'}).first().waitFor();
  await section.getByText('缺证据 1', {exact:true}).first().waitFor();
  await section.getByText('按需求查看证据与缺口', {exact:true}).click();
  assert.equal(await section.getByRole('link', {name:'原始批次'}).getAttribute('href'), '?ui_batch=' + id);
  assert.equal(await section.getByText('Android · 2.0.6 · Build 528', {exact:true}).isVisible(), true);
});

for (const width of [1920, 390]) test('overview uses available space and keeps reports accessible at ' + width, async t => {
  const firstName = '我的页面入口跨端验收与打印记录流程验证（iOS）';
  const homeTests = Array.from({length: 6}, (_, index) => ({
    ui_batch_id: 'uib_' + String(index + 1).repeat(32), case_names: [index ? '测试记录 ' + (index + 1) : firstName],
    app_name: '智小白3D', case_count: 38, status: 'failed', execution_settled: true, created_ns: 1796191200000000000 - index * 1000000,
    devices: [{name:'iPhone 13'}],
  }));
  const {page} = await open(t, {width, homeTests});
  const recent = page.getByRole('region', {name: '最近真机测试结果'});
  await recent.getByText(firstName, {exact:true}).waitFor();
  const [workbench, editor, command, results, tools] = await Promise.all([
    page.locator('.ui-practice-page').boundingBox(), page.locator('#editor-area').boundingBox(),
    page.locator('.workbench-command').boundingBox(), recent.boundingBox(),
    page.getByRole('region', {name:'选择测试任务'}).boundingBox(),
  ]);
  assert.ok(workbench.width >= editor.width * .85, 'the overview uses available editor width');
  if (width > 1000) {
    const release = await page.locator('article[data-entry=release]').boundingBox();
    const daily = await page.locator('article[data-entry=regression]').boundingBox();
    assert.ok(Math.abs(tools.width-command.width) < 2 && tools.y >= command.y + command.height);
    assert.ok(daily.x >= release.x + release.width);
    const queue = await page.locator('.wb-queue').boundingBox();
    assert.ok(Math.abs(release.width-daily.width)<2 && queue.y>=daily.y+daily.height);
    assert.ok(Math.abs(results.width-tools.width)<2 && results.y>=queue.y+queue.height);
  } else {
    assert.ok(results.y >= command.y + command.height, 'the result card follows the command');
  }
  assert.equal(await recent.locator('.workbench-recent-runs>a').count(), 5);
  assert.equal(await recent.getByText('38 条用例', {exact:false}).count(), 5);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  if (process.env.WORKBENCH_WIDE_PREVIEW) await page.screenshot({path: process.env.WORKBENCH_WIDE_PREVIEW + width + '.png'});
  await recent.getByRole('button', {name: '我的真机报告'}).click();
  await page.getByRole('heading', {name: '我的真机报告'}).waitFor();
});

test('access-controlled layout and narrow viewport expose only usable navigation', async t => {
  const {page, nav} = await open(t, {width: 390, configure: false, search: '?workbench_view=reports'});
  assert.equal(await nav.getByRole('button', {name: '测试报告'}).getAttribute('aria-current'),'page');
  await nav.getByRole('button', {name: '我的工作台'}).click();
  assert.equal(await page.getByRole('textbox', {name: '输入需求测试指令'}).count(), 0);
  assert.equal(await page.getByRole('button', {name: '选择用例和手机'}).isVisible(), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
});

test('legacy Agent controls and maintenance links live in the unified workbench', async t => {
  const {page, nav} = await open(t);
  const sidebar = page.locator('#workflow-nav');
  for (const key of ['dashboard','agent_history','agent_confirm','ui_reports','ui_monkey','mobile_tracking']) {
    assert.equal(await sidebar.locator('[data-workflow="' + key + '"]').isVisible(), false);
  }
  await nav.getByRole('button', {name: '测试报告'}).click();
  await page.getByRole('button', {name: '自动化运行记录', exact: true}).waitFor();
  await page.getByRole('button', {name: '待我确认', exact: true}).waitFor();
  assert.equal(await nav.getByRole('button', {name: '高级执行'}).count(), 0);
  await nav.getByRole('button', {name: '更多工具'}).click();
  await page.getByRole('heading', {name: '调试执行'}).waitFor();
  await page.getByRole('button', {name: 'Agent 调试', exact: true}).click();
  await page.getByRole('heading', {name: 'Agent 调试'}).waitFor();
  await page.getByText('千问', {exact: true}).waitFor();
  assert.equal(await page.getByRole('button', {name: '加载更多模型'}).count(), 0);
  assert.equal(await page.locator('#agent-model-search').count(), 0);
  assert.equal(await page.evaluate(() => agentPayloadFromForm().modelProviderId), 'qwen_plus');
  assert.equal(await sidebar.locator('[data-workflow="config"]').count(), 0);
  await page.getByRole('button', {name: '返回测试工作台'}).click();
  await page.getByRole('textbox', {name: '输入需求测试指令'}).waitFor();
});


test('my versions exposes assigned nodes, version drilldown, evidence and the existing command', async t => {
  const {page, nav} = await open(t, {width: 1280});
  await nav.getByRole('button', {name: '需求与发版'}).click();
  await page.getByRole('heading', {name: '我的版本'}).waitFor();
  await page.getByRole('heading', {name: '线盒色号筛选'}).waitFor();
  assert.equal(await page.getByRole('img', {name: '待我处理 1 项，已完成 1 项'}).count(), 1);
  assert.equal(await page.getByRole('link', {name: '冒烟 · 通过 · 查看报告'}).getAttribute('href'),
    '?ui_batch=uib_' + 'b'.repeat(32));
  assert.equal(await page.getByRole('link', {name: 'AgileTC 用例'}).count(), 1);
  await page.getByRole('button', {name: '待我处理 1 条', exact: true}).click();
  assert.equal(await page.getByRole('heading', {name: '已完成需求'}).count(), 0);
  await page.getByRole('button', {name: /智小白3D-V2.0.5/}).click();
  await page.getByText('这个版本当前没有需要你处理的需求。').waitFor();
  await page.getByRole('button', {name: '全部需求 1 条', exact: true}).click();
  await page.getByRole('heading', {name: '上一个版本需求'}).waitFor();
  await page.getByRole('button', {name: /智小白3D-V2.0.6/}).click();
  await page.getByRole('button', {name: '准备冒烟计划'}).click();
  assert.equal(await page.getByRole('textbox', {name: '输入需求测试指令'}).inputValue(),
    '帮我测一下需求 https://project.feishu.cn/example/story/detail/101');
});

test('my versions stays within the page at mobile width', async t => {
  const {page} = await open(t, {width: 390, search: '?workbench_view=requirements'});
  await page.getByRole('heading', {name: '线盒色号筛选'}).waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
});

test('material blocker is visible in my versions and opens the original task', async t => {
  const {page} = await open(t, {search: '?workbench_view=requirements', waiting: true});
  await page.getByText('需求文档 · PRD 尚未登记到工作台的读取范围', {exact: true}).waitFor();
  await page.getByRole('link', {name: '查看当前测试任务'}).click();
  await page.getByText('线盒色号筛选 · 等待材料，补齐后自动继续', {exact: true}).waitFor();
  await page.getByRole('listitem').filter({hasText:'PRD 尚未登记到工作台的读取范围'}).waitFor();
  assert.equal(await page.getByRole('textbox', {name: '输入需求测试指令'}).inputValue(), '');
});

test('version numbers take priority over update dates and manual selection survives a refresh', async t => {
  const version = (id, title, updated_at) => ({id, project: 'example', title, updated_at,
    requirements: [{id, title: '需求 ' + id, status: 'todo'}]});
  const old = version('4', '智小白3D-V2.0.4', 1796191200000);
  const topic = version('9', 'EP3 PLUS 打印成功率专项', 1796104800000);
  const latest = version('6', '智小白3D-V2.0.6', 1796018400000);
  const next = version('10', '智小白3D-V2.0.10', 1796018300000);
  const {page} = await open(t, {search: '?workbench_view=requirements',
    versionResponses: [[old, topic, latest], [old, topic, latest, next]]});
  const list = page.getByRole('navigation', {name: '版本列表'});
  const titles = () => list.locator('.workbench-version-tile-heading > strong').allTextContents();
  await list.getByRole('button', {name: /V2\.0\.6/}).waitFor();
  assert.deepEqual(await titles(), [latest.title, old.title, topic.title]);
  assert.equal(await list.getByRole('button', {name: /V2\.0\.6/}).getAttribute('aria-pressed'), 'true');

  await page.getByRole('button', {name: '刷新版本'}).click();
  await list.getByRole('button', {name: /V2\.0\.10/}).waitFor();
  assert.deepEqual(await titles(), [next.title, latest.title, old.title, topic.title]);
  assert.equal(await list.getByRole('button', {name: /V2\.0\.10/}).getAttribute('aria-pressed'), 'true');

  await list.getByRole('button', {name: /V2\.0\.4/}).click();
  const response = page.waitForResponse(/\/my-versions$/);
  await page.getByRole('button', {name: '刷新版本'}).click();
  await response;
  await page.getByRole('button', {name: '刷新版本'}).waitFor();
  assert.equal(await list.getByRole('button', {name: /V2\.0\.4/}).getAttribute('aria-pressed'), 'true');
});


test('the private command link opens one requirement report with distinct results and evidence', async t => {
  const id = 'c'.repeat(64);
  const batch = 'uib_' + 'e'.repeat(32);
  const {page} = await open(t, {search: '?workbench_view=home&requirement_command=' + id, initialWorkflow: 'ui_schedules', qaReport: {
    id, title: '多色线盒检索优化', status: 'qa_report_incomplete',
    qa_report: {
      planning_version_id: '102', accepted: false,
      platforms: [{platform: 'android', version: '2.0.5', build: '524', smoke: {status: 'passed'},
        regression: {status: 'failed', id: batch, passed: 1, total: 4,
          case_counts: {passed: 1, failed: 1, blocked: 1, not_run: 1, incomplete: 0},
          concerns: [{status: 'blocked', title: '首次进入提示', reason: 'QA 设备未就绪'}]}},
        {platform: 'ios', version: '2.0.4', build: '235', smoke: {status: 'passed'},
          regression: {status: 'preflight_blocked'}}],
    },
  }});
  await page.getByRole('heading', {name: 'QA 验收报告'}).waitFor();
  await page.getByText('Android · 2.0.5 · Build 524', {exact: true}).waitFor();
  await page.getByText('iOS · 2.0.4 · Build 235', {exact: true}).waitFor();
  await page.getByText('回归 · 前置阻塞', {exact: true}).waitFor();
  await page.getByText('通过 1 · 失败 1 · 阻塞 1 · 未执行 1 · 未完成 0', {exact: true}).waitFor();
  await page.getByRole('heading', {name: '失败与阻塞明细'}).waitFor();
  await page.getByText('QA 设备未就绪', {exact: true}).waitFor();
  assert.equal(await page.getByRole('link', {name: '查看执行证据'}).getAttribute('href'), '?ui_batch=' + batch);
  assert.equal(await page.getByText(/飞书节点完成/).count(), 0);
});


test('QA report saves manual Pad coverage and unfiled counts without starting a test or filing issues', async t => {
  const id = 'f'.repeat(64);
  const report = {id, title: '多色线盒检索优化', status: 'qa_report_ready', details_revision: 'original',
    qa_report: {planning_version_id: '102', accepted: false, platforms: [],
      details: {coverage: {}, note: '', unfiled: {}, filed: []},
      defect_statistics: {fatal: 0, serious: 0, normal: 0, minor: 0, unknown: 0, total: 0,
        filed: 0, unfiled: null, verified_fixed: 0}}};
  const {page} = await open(t, {width: 390, search: '?workbench_view=home&requirement_command=' + id, qaReport: report,
    qaDetails(body) {
      assert.deepEqual(body, {id, version: '102', revision: 'original', details: {
        coverage: {pad: 'passed'}, note: 'iPad 手工核对主链路',
        unfiled: {normal: {count: 3, verified_fixed: 2}}, filed: [{id: '123456', grade: 'serious'}],
      }});
      return {...report, details_revision: 'saved',
        qa_report: {...report.qa_report, details: body.details,
          defect_statistics: {fatal: 0, serious: 1, normal: 3, minor: 0, unknown: 0, total: 4,
            filed: 1, unfiled: 3, verified_fixed: 2}}};
    },
  });
  await page.getByText('未提单数量待补录', {exact: false}).waitFor();
  await page.getByRole('button', {name: '补录测试范围与缺陷'}).click();
  await page.getByLabel('Pad', {exact: true}).selectOption('passed');
  await page.getByLabel('机型、版本或测试说明（选填）').fill('iPad 手工核对主链路');
  await page.getByLabel('一般累计数').fill('3');
  await page.getByLabel('一般已复测通过数').fill('2');
  await page.getByLabel('已有飞书缺陷（选填）').fill('123456 严重');
  await page.getByRole('button', {name: '保存补录'}).click();
  await page.getByText('已记录 4 个 · 已提单 1 · 未提单 3，其中复测通过 2').waitFor();
  await page.locator('.workbench-qa-platforms article').filter({hasText: 'Pad'}).getByText('人工验证通过').waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
});


test('a progress question shows lifecycle evidence and opens the exact requirement report command', async t => {
  const link = 'https://project.feishu.cn/example/story/detail/101';
  const failed = 'uib_' + 'a'.repeat(32);
  const blocked = 'uib_' + 'b'.repeat(32);
  const {page} = await open(t, {progressResult: {status: 'requirement_progress', title: '多色线盒检索优化', progress: {
    stage: 'qa', version: '123', link, configured: true, materials: [],
    api_test: {status: 'api_passed', api_execution_id: 'f597d367-4d18-43af-8e18-c6dc3faed103'},
    milestones: [{label: '测试冒烟', status: 'done'}, {label: 'QA测试环境验证', status: 'active'}],
    runs: [{platform: 'android', build: '524', batches: {regression: {status: 'failed', id: failed}}},
      {platform: 'ios', build: '235', batches: {regression: {status: 'preflight_blocked', id: blocked}}}],
    next_steps: [{kind: 'inspect_failure', platform: 'android', batch_id: failed},
      {kind: 'resolve_preflight', platform: 'ios', batch_id: blocked}],
  }}});
  const input = page.getByRole('textbox', {name: '输入需求测试指令'});
  await input.fill('多色线盒测到哪了，下一步做什么');
  await page.getByRole('button', {name: '提交指令'}).click();
  await page.getByRole('heading', {name: '需求测试进展'}).waitFor();
  assert.match(await page.getByRole('link', {name: '查看接口执行报告'}).getAttribute('href'), /executionId=/);
  assert.equal(await page.getByRole('link', {name: 'Android · 打开执行证据，核对失败步骤'}).getAttribute('href'), '?ui_batch=' + failed);
  assert.equal(await page.getByRole('link', {name: 'iOS · 查看前置条件，补齐后再复测'}).getAttribute('href'), '?ui_batch=' + blocked);
  await page.locator('.workbench-qa-report').getByRole('button', {name: '生成 QA 报告'}).click();
  assert.equal(await input.inputValue(), '生成 QA 报告 ' + link);
});


test('version progress separates people, blockers and mobile versus API evidence', async t => {
  const execution = 'f597d367-4d18-43af-8e18-c6dc3faed103';
  const {page} = await open(t, {search: '?workbench_view=requirements', versionResponses: [[{
    id: '23', project: 'example', title: '智小白3D-V2.0.6', updated_at: 1796191200000,
    requirements: [
      {id: '101', title: '请我确认的需求', status: 'todo', workflow_status: 'todo'},
      {id: '102', title: '接口与真机测试', status: 'blocked', workflow_status: 'waiting',
        commands: {run_api_tests: {id: 'e'.repeat(64), status: 'api_failed', api_execution_id: execution,
          api_cases: [{name: '积分余额', status: 'PASSED'}, {name: '兑换配置', status: 'FAILED'}]}},
        runs: [{platform: 'ios', version: '2.0.6', build: '235', installed: true,
          batches: {smoke: {id: 'uib_' + 'b'.repeat(32), status: 'preflight_blocked'}}}]},
    ],
  }]]});
  const board = page.locator('.workbench-versions');
  await board.getByRole('heading', {name: '接口与真机测试'}).waitFor();
  const receipt = board.locator('article').filter({has: page.getByRole('heading', {name: '接口与真机测试'})});
  assert.equal(await receipt.getByRole('link', {name: '查看接口执行报告'}).getAttribute('href'),
    '/api-test/#/runs?executionId=' + execution);
  await receipt.getByText('1 通过 · 1 失败').waitFor();
  const next = receipt.getByRole('region', {name: '下一步'});
  assert.equal(await next.getByRole('link', {name: '查看受阻原因'}).getAttribute('href'), '?ui_batch=uib_' + 'b'.repeat(32));
  assert.equal(await receipt.getByRole('link', {name: /预检受阻，业务未执行/}).count(), 1);
  assert.equal(await board.locator('.workbench-version-stats [data-state="todo"] strong').textContent(), '1');
  assert.equal(await board.locator('.workbench-version-stats [data-state="blocked"] strong').textContent(), '1');
  await board.getByRole('button', {name: '待我处理 1 条', exact: true}).click();
  assert.equal(await board.getByRole('heading', {name: '接口与真机测试'}).count(), 0);
  await board.getByRole('button', {name: '执行受阻 1 条', exact: true}).click();
  assert.equal(await board.getByRole('heading', {name: '请我确认的需求'}).count(), 0);
});


test('home opens my own to-do across versions and puts a safe next action first', async t => {
  const story = {
    id: '208', title: '待我设计的拼图需求', status: 'todo', command_configured: true,
    link: 'https://project.feishu.cn/example/story/detail/208',
    steps: [{label: '测试用例设计', status: 'todo', phase: 'design', mine: true}],
  };
  const {page} = await open(t, {versionResponses: [[
    {id: '25', project: 'example', title: '智小白3D-V2.0.7', updated_at: 1796191200000,
      requirements: [{id: '251', title: '还在开发的需求', status: 'waiting'}]},
    {id: '23', project: 'example', title: '智小白3D-V2.0.6', updated_at: 1796151200000,
      requirements: [story, {id: '209', title: '已结束的验证', status: 'done'}]},
  ]]});
  const writes = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/requirement-design\/command/.test(request.url())) writes.push(request);
  });
  await page.getByRole('button', {name: '看我的待办'}).click();
  await page.getByRole('heading', {name: '待我设计的拼图需求'}).waitFor();
  assert.equal(await page.getByRole('heading', {name: '还在开发的需求'}).count(), 0);
  assert.equal(await page.getByRole('heading', {name: '已结束的验证'}).count(), 0);
  assert.equal(await page.getByRole('button', {name: '待我处理 1 条', exact: true}).getAttribute('aria-pressed'), 'true');
  const card = page.locator('.workbench-version-story').filter({hasText: story.title});
  await card.getByRole('region', {name: '下一步'}).getByRole('button', {name: '准备生成用例'}).click();
  assert.equal(await page.getByRole('textbox', {name: '输入需求测试指令'}).inputValue(),
    '帮我生成这条需求的测试用例：' + story.link);
  assert.equal(writes.length, 0);
});

for (const width of [1850, 390]) test('test record layout stays readable at ' + width, async t => {
  const {page, nav} = await open(t, {width});
  await nav.getByRole('button', {name: '测试报告'}).click();
  await page.getByRole('button', {name: '我的真机报告'}).click();
  await page.getByRole('heading', {name: '我的真机报告'}).waitFor();
  const row = page.locator('.ui-simple-report-row');
  await row.waitFor();
  assert.equal(await page.locator('[data-ui-history-columns]').isVisible(), width > 1000);
  await row.click();
  const detail = page.getByRole('region', {name: '选中测试的详情'});
  await detail.waitFor();
  if (width > 1000) {
    const [listBox, detailBox] = await Promise.all([row.boundingBox(), detail.boundingBox()]);
    assert.ok(detailBox.x >= listBox.x + listBox.width, 'detail opens beside the list');
  }
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await detail.getByRole('button', {name: '返回记录'}).click();
  assert.equal(await detail.isVisible(), false);
  assert.equal(await row.evaluate(node => node === document.activeElement), true);
});

test('build rows show acceptance on demand and retain their actions after refresh', async t => {
  const {page, nav} = await open(t);
  await nav.getByRole('button', {name: '更多工具'}).click();
  await page.getByRole('button', {name: '发包验收'}).click();
  const record = page.locator('.build-record');
  await record.locator('summary').getByText('Android 2.0.6 · Build 524').waitFor();
  await page.getByRole('combobox', {name: '复验环境'}).waitFor();
  assert.match(await page.locator('[data-build-environment] option:checked').innerText(),/测试环境.*仅核验/);
  const verify = record.getByRole('button', {name: '复验当前安装版'});
  assert.equal(await verify.isVisible(), false);
  await record.locator('summary').click();
  await verify.waitFor();
  assert.match(await record.innerText(),/执行前.*测试环境.*不切换/);
  await record.getByText('构建分支：feature/示例', {exact:true}).waitFor();
  const response = page.waitForResponse(/mobile-builds$/);
  await page.getByRole('button', {name: '刷新显示'}).click();
  await response;
  await verify.waitFor();
  assert.equal(await record.evaluate(node => node.open), true);
});

test('receipt-only builds explain automatic intake and why retest is unavailable', async t => {
  const {page, nav} = await open(t, {width: 390, buildWorkflow: {
    channels: [{platform: 'ios', synchronized_at: Math.floor(Date.now() / 1000)}],
    builds: [{message_id: 'om_pad', platform: 'ios', edition: 'tablet', version: '2.0.5',
      build: '209', code: '42', created: 1796191200000, status: 'observed', release_note: '2.0.6'}],
  }});
  await nav.getByRole('button', {name: '更多工具'}).click();
  await page.getByRole('button', {name: '发包验收'}).click();
  await page.getByText('平台每分钟自动同步飞书打包群。', {exact: false}).waitFor();
  const record = page.locator('.build-record');
  await record.getByText('仅收包', {exact: true}).waitFor();
  await record.getByText('更新说明：2.0.6', {exact: true}).waitFor();
  assert.equal(await page.getByRole('combobox', {name: '复验环境'}).isVisible(), false);
  await record.locator('summary').click();
  await record.getByText('这条构建还没有关联验收任务，也没有真机安装回执。').waitFor();
  assert.equal(await record.getByRole('button').count(), 0);
  const preflight = page.locator('details.build-preflight');
  await preflight.getByText('0 / 1 台就绪').waitFor();
  assert.equal(await preflight.getByText('所选执行器已离线', {exact: false}).isVisible(), false);
  await preflight.locator('summary').click();
  await preflight.getByText('所选执行器已离线', {exact: false}).waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
});

test('Qwen history keeps trajectory visible and restores an expanded record after refresh', async t => {
  const {page, nav} = await open(t);
  await nav.getByRole('button', {name: '测试报告'}).click();
  await page.getByRole('button', {name: '自动化运行记录'}).click();
  const row = page.locator('.agent-history-compact');
  await row.getByText('拼图执行记录').waitFor();
  await row.getByRole('button', {name: '查看轨迹'}).waitFor();
  const details = row.locator('.agent-history-details');
  assert.equal(await details.evaluate(node => node.open), false);
  await details.getByText('运行详情与操作', {exact:true}).click();
  const refresh = page.waitForResponse(/\/agent-runs\?/);
  await page.getByRole('button', {name: '刷新历史'}).click();
  await refresh;
  await details.getByText('模式：安全自动').waitFor();
  assert.equal(await details.evaluate(node => node.open), true);
});

test('progress shows live node requirements and links its separate design receipt', async t => {
  const job = 'c'.repeat(64);
  const {page} = await open(t, {progressResult: {
    status: 'requirement_progress', title: '得勋章送耗材方案', progress: {
      stage: 'development', version: '52', configured: true, materials: [], runs: [],
      milestones: [
        {label: '测试用例设计', status: 'active', missing_fields: ['schedule', 'estimate'], schedule_verified: true},
        {label: '测试用例评审', status: 'waiting'},
      ],
      design_task: {id: job, case_count: 28, version_verified: false, unresolved_expectations: 7, script_cases: 27},
      next_steps: [{kind: 'verify_design_fields'}],
    },
  }});
  await page.getByRole('textbox', {name: '输入需求测试指令'}).fill('多色线盒测到哪了，下一步做什么');
  await page.getByRole('button', {name: '提交指令'}).click();
  const design = page.getByRole('link', {name: /查看用例设计任务.*28 条用例.*7 项预期待评审.*任务版本待核对/});
  assert.equal(await design.getAttribute('href'), '?workbench_view=home&requirement_command=' + job);
  await page.getByText('待补 总排期、总估分', {exact: true}).waitFor();
  await page.getByText('核对当前飞书节点的排期和估分', {exact: true}).waitFor();
});

test('design task offers one version-bound PRD-only confirmation when Figma is unavailable', async t => {
  const pendingDesign = {
    id: 'd'.repeat(64), title: '得勋章送耗材方案', status: 'awaiting_design_confirmation',
    confirmation_revision: 'e'.repeat(64),
    materials: [
      {source: 'prd', status: 'verified'},
      {source: 'figma', status: 'waiting', reason: 'figma_not_found'},
    ],
  };
  const {page} = await open(t, {pendingDesign, search: '?workbench_view=home&requirement_command=' + pendingDesign.id});
  await page.getByText('需求文档 · 正文已读', {exact: true}).waitFor();
  await page.getByText('Figma · 在已授权范围内未找到匹配的设计稿', {exact: true}).waitFor();
  await page.getByRole('button', {name: '先按需求文档生成'}).click();
  await page.getByText('已确认按需求文档生成，视觉效果待核对。', {exact: true}).waitFor();
});


test('需求卡只在覆盖合格时提供无设计稿确认，并显示飞书前置等待', async t => {
  const draft = {id: '2'.repeat(64), title: '机器装扮模块', status: 'prd_only_design_ready',
    case_count: 4, prd_sync_confirmation_revision: '9'.repeat(64)};
  const steps = [{label: '测试用例设计', status: 'waiting', phase: 'design', mine: true}];
  const {page} = await open(t, {search: '?workbench_view=requirements', prdSync: draft, versionResponses: [[{
    id: '52', project: 'example', title: '智小白3D-V2.0.8', updated_at: 1796911200000,
    requirements: [
      {id: '101', title: '机器装扮模块', status: 'waiting', steps,
        link: 'https://project.feishu.cn/example/story/detail/101', commands: {design_cases: draft}},
      {id: '102', title: 'EPONE设备异常分级展示', status: 'waiting', steps,
        link: 'https://project.feishu.cn/example/story/detail/102', commands: {design_cases: {
          ...draft, id: '3'.repeat(64), status: 'prd_design_coverage_pending', case_count: 10}}},
    ],
  }]]});
  const eligible = page.locator('article').filter({has: page.getByRole('heading', {name: '机器装扮模块'})});
  const blocked = page.locator('article').filter({has: page.getByRole('heading', {name: 'EPONE设备异常分级展示'})});
  await blocked.getByText(/覆盖待核对/).first().waitFor();
  assert.equal(await blocked.getByRole('button', {name: '确认无设计稿并同步'}).count(), 0);
  await eligible.getByRole('button', {name: '确认无设计稿并同步'}).click();
  await eligible.getByText(/已确认无设计稿，飞书设计节点开始后继续/).waitFor();
  assert.equal(await eligible.getByRole('button', {name: '确认无设计稿并同步'}).count(), 0);
});

test('任务详情能提交无设计稿同步确认', async t => {
  const draft = {id: '6'.repeat(64), title: '机器装扮模块', status: 'prd_only_design_ready',
    case_count: 4, prd_sync_confirmation_revision: '7'.repeat(64)};
  const {page} = await open(t, {search: '?workbench_view=home&requirement_command='+draft.id, prdSync: draft});
  await page.getByRole('button', {name: '确认无设计稿并同步'}).click();
  await page.getByText(/已确认无设计稿，飞书设计节点开始后继续/).waitFor();
});

test('原版本任务可明确提交设计与评审的核对请求', async t => {
  const draft = {id: '6'.repeat(64), title: '种草激励方案', status: 'prd_only_design_ready',
    case_count: 8, prd_image_count: 3, prd_sync_confirmation_revision: '7'.repeat(64)};
  const {page} = await open(t, {search: '?workbench_view=home&requirement_command='+draft.id, prdSync: draft, finishReview: true});
  await page.getByText('已读取 PRD 内嵌图片 3 张').waitFor();
  const request = page.waitForRequest(r => r.url().endsWith('/command/confirm-prd-sync') && r.method() === 'POST');
  await page.getByRole('button', {name: '同步并核对飞书用例评审'}).click();
  assert.deepEqual((await request).postDataJSON(), {
    id: draft.id, revision: draft.prd_sync_confirmation_revision, finish_review: true,
  });
});


test('原任务通过原文和说明复核具体审计发现', async t => {
  const run = '3'.repeat(32);
  const finding = {id: '4'.repeat(24), case: 'C1', title: '账号权限用例', sources: ['P1', 'V1'],
    reason: '审计认为缺少账号适用范围'};
  const draft = {id: '5'.repeat(64), title: '系统报表', status: 'prd_design_coverage_pending',
    design: {design_id: run, source_id: '6'.repeat(64)}, coverage_review_findings: [finding]};
  const quote = '仅企业账号可导出。';
  const note = '该条款给出明确的账号范围。';
  const {page} = await open(t, {pendingDesign: draft, search: '?workbench_view=home&requirement_command=' + draft.id,
    coverageReview(payload) {
      assert.deepEqual(payload, {id: draft.id, run, finding: finding.id, clause: 'P1', quote, note});
      return {...draft, status: 'prd_design_rechecking',
        coverage_review: {run, findings: {[finding.id]: {clause: 'P1', excerpt: quote, note}}}};
    }});
  await page.getByText('复核审计判定 · 账号权限用例', {exact: true}).click();
  await page.getByRole('textbox', {name: '支持当前断言的原文'}).fill(quote);
  await page.getByRole('textbox', {name: '复核说明'}).fill(note);
  await page.getByRole('button', {name: '保存复核并重新核对'}).click();
  await page.getByText(/复核已保存，平台正在重新核对/).waitFor();
  await page.getByText('查看已保存的审计复核', {exact:true}).click();
  await page.getByText('P1 · ' + quote + ' · ' + note, {exact:true}).waitFor();
  assert.equal(await page.getByRole('button', {name: '确认无设计稿并同步'}).count(), 0);
});


test('已完成设计的原任务重新读取材料且保留官方节点结果', async t => {
  const previous = 'b'.repeat(64);
  const current = 'c'.repeat(64);
  const draft = {id:'a'.repeat(64), title:'用户分享', status:'completed', design_node:'completed',
    design:{source_id:previous, design_id:'1'.repeat(32)}};
  const refresh = {status:'draft_ready', case_count:4, figma_frame_count:2, prd_image_count:1,
    review_node:'not_configured', design:{source_id:current, design_id:'2'.repeat(32)}};
  const {page} = await open(t, {pendingDesign:draft, materialRefresh:refresh,
    search:'?workbench_view=home&requirement_command='+draft.id});
  await page.getByRole('button',{name:'重新读取 PRD/Figma 并生成草稿'}).click();
  await page.getByText('飞书流程无独立测试用例评审节点',{exact:true}).waitFor();
  assert.equal(await page.getByRole('link',{name:'查看本轮草稿和材料'}).getAttribute('href'), '?design_source='+current);
  assert.equal(await page.getByRole('link',{name:'查看用例设计与材料依据'}).getAttribute('href'), '?design_source='+previous);
  assert.equal(await page.getByRole('button',{name:'同步并核对飞书用例评审'}).count(), 0);
});

test('cross-version queue keeps the matching version, filters and focus without submitting work', async t => {
  const shared = {id:'202', title:'同一条需求'};
  const {page,nav} = await open(t,{versionResponses:[[
    {project:'a',id:'20',title:'应用 V2.0.7',requirements:[{...shared,status:'done'}]},
    {project:'a',id:'19',title:'应用 V2.0.6',requirements:[
      {id:'201',title:'开发中的需求',status:'waiting'},
      {...shared,status:'blocked',current_nodes:['测试冒烟']},
      ...Array.from({length:9}, (_,i)=>({id:String(300+i),title:'待办 '+i,status:'todo'})),
    ]},
  ]]});
  const queue=page.getByRole('region',{name:'跨版本需求'});
  const writes=[];
  page.on('request',req=>{ if(req.method()==='POST') writes.push(req.url()); });
  await queue.getByText('测试冒烟').waitFor();
  assert.equal(await queue.locator('.wb-queue-row').count(),1);
  await queue.getByRole('button',{name:/待我处理/}).click();
  await queue.getByRole('button',{name:'下一页'}).click();
  assert.equal(await queue.locator('.wb-queue-row').count(),2);
  await queue.getByRole('button',{name:/全部/}).click();
  const search = queue.getByRole('searchbox');
  await search.fill('找不到');
  await queue.getByRole('button',{name:'清除筛选'}).click();
  await search.fill('202');
  await queue.getByRole('button',{name:/同一条需求/}).click();
  assert.equal(await page.getByRole('button',{name:/应用 V2.0.6/}).getAttribute('aria-pressed'),'true');
  assert.equal(await page.locator(':focus').innerText(),'同一条需求');
  await nav.getByRole('button',{name:'我的工作台'}).click();
  assert.equal(await search.inputValue(),'202');
  assert.equal(await queue.locator('.wb-queue-row').count(),1);
  assert.deepEqual(writes,[]);
});

test('the failure filter preserves original report links between tabs and does not count cancelled as failed', async t => {
  const homeTests=['cancelled','failed','passed'].map((status,i)=>({
    status,ui_batch_id:'uib_'+String(i+1).repeat(32),execution_settled:true,case_count:1,
    created_ns:1796191200000000000,case_names:['记录'+i],
  }));
  const {page,nav}=await open(t,{homeTests});
  const recent=page.getByRole('region',{name:'最近真机测试结果'});
  await recent.getByRole('button',{name:'仅看失败'}).click();
  await nav.getByRole('button',{name:'测试报告'}).click();
  assert.equal(await recent.getByRole('link').count(),1);
  assert.equal(await recent.getByRole('link').getAttribute('href'),'?ui_batch=uib_'+'2'.repeat(32));
  await recent.getByRole('button',{name:'仅看失败'}).click();
  await nav.getByRole('button',{name:'我的工作台'}).click();
  assert.equal(await recent.getByRole('link').count(),3);
});

test('release evidence stays full width, separates failed batches from missing and preserves the report on return', async t => {
  const missing={verified:0, missing:1, unverified:0, incomplete:0};
  const counts={passed:1,failed:0,blocked:0,not_run:0,incomplete:0};
  const batch='uib_'+'e'.repeat(32);
  const record={status:'failed',id:batch,archived:true,settled:true,case_counts:counts};
  const versionReport={title:'应用 V2.0.6',case_count:8,defects:{status:'ready',count:0},
    conclusion:{title:'测试完成',verdict:'待确认',note:'已核对飞书',pending:['冒烟终态失败']},
    requirements:[{id:'1',title:'目标需求',cases:{count:8},acceptance:{stage:'验收完成'}}],
    execution:{target:'2.0.6',summary:{
      android:{smoke:{...missing,verified:1,missing:0,failed_batches:1,case_counts:counts},regression:missing},
      ios:{smoke:missing,regression:{...missing,missing:0,unverified:1}}},
      coverage:{1:{android:{build:'528',references:[],phases:{smoke:record,regression:{status:'missing'}}},
        ios:{references:[],phases:{smoke:{status:'missing'},regression:{status:'unverified'}}}}}}};
  const {page}=await open(t,{width:1440,versionReport,search:'?workbench_view=home&version_report='+encodeURIComponent('https://project.feishu.cn/example/version/detail/23')});
  const matrix=page.getByRole('table',{name:'需求分端批次终态'});
  await matrix.waitFor();
  assert.equal(await matrix.getByText('缺证据',{exact:true}).count(),2);
  assert.equal(await matrix.getByText('待核验',{exact:true}).count(),1);
  assert.equal(await matrix.getByRole('link',{name:/Android 冒烟 · 批次失败/}).getAttribute('href'),'?ui_batch='+batch);
  assert.equal(await page.getByRole('region',{name:'最近真机测试结果'}).count(),0);
  const width=async selector=>(await page.locator(selector).boundingBox()).width;
  assert.ok(await width('[data-workbench-version-report]')>await width('#editor-area')*.85);
  await page.getByText('用例最新尝试 · 通过 1',{exact:true}).first().waitFor();
  const writes=[];
  page.on('request',req=>{if(req.method()==='POST')writes.push(req.url());});
  await page.getByRole('button',{name:'返回概览'}).click();
  await page.getByRole('searchbox',{name:'搜索需求或版本'}).waitFor();
  assert.equal(await matrix.isVisible(),false);
  await page.getByRole('button',{name:'查看当前报告'}).click();
  assert.equal(await matrix.isVisible(),true);
  assert.deepEqual(writes,[]);
});

test('version detail keeps unmatched devices out of next steps and returns to the existing filter without submitting', async t => {
  const batch = 'uib_' + 'c'.repeat(32);
  const url = 'https://project.feishu.cn/example/story/detail/81';
  const {page,nav} = await open(t, {width:390,versionResponses:[[{id:'12', project:'example',title:'应用-V2.0.6',
    requirements:[
      {id:'80',title:'要处理的需求',status:'todo'},
      {id:'81',title:'线盒优化',link:url,command_configured:true,status:'done',runs:[
        {platform:'ios',version:'2.0.4',build:'235',batches:{regression:{id:batch,status:'preflight_blocked'}}},
        {platform:'android',build:'524',batches:{smoke:{id:'uib_'+'d'.repeat(32),status:'failed'}}},
      ]},
      {id:'82',title:'其他需求',status:'done'},
    ],
  }]]});
  const writes = [];
  page.on('request',r=>{if(r.method()!=='GET')writes.push(r.url());});
  const queue = page.locator('.wb-queue');
  await queue.getByRole('searchbox').fill('线盒');
  await queue.getByRole('button',{name:'查看全部状态的 1 条匹配需求'}).click();
  await queue.locator('.wb-queue-row').click();
  const row = page.locator('.workbench-version-story').first();
  await row.getByText('个人节点完成').waitFor();
  await row.getByText('暂无可确认属于本版的真机批次。').waitFor();
  assert.equal(await row.getByRole('region',{name:'下一步'}).getByRole('link').count(),0);
  await row.locator('.wb-references summary').click();
  assert.equal(await row.getByRole('link',{name:/回归 · 预检受阻/}).getAttribute('href'),'?ui_batch='+batch);
  await row.getByText('版本待核对',{exact:true}).waitFor();
  await row.getByRole('button',{name:'收起 线盒优化'}).click();
  assert.equal(await row.locator('.workbench-version-evidence').isVisible(),false);
  await row.getByRole('button',{name:'展开 线盒优化'}).click();
  await row.getByRole('button',{name:'准备 QA 报告'}).click();
  assert.equal(await page.getByRole('textbox',{name:'输入需求测试指令'}).inputValue(),'生成 QA 报告 '+url);
  assert.equal(await queue.getByRole('searchbox').inputValue(),'线盒');
  assert.equal(await nav.getByRole('button',{name:'我的工作台'}).getAttribute('aria-current'),'page');
  assert.deepEqual(writes,[]);
});

test('a denied refresh clears version details and the hidden overview queue, including the previous search', async t => {
  const {page, nav} = await open(t,{search:'?workbench_view=home'});
  const queue = page.locator('.wb-queue');
  await queue.getByRole('searchbox').fill('线盒');
  await queue.getByRole('button',{name:/线盒色号筛选/}).click();
  await page.locator('.workbench-version-story').first().waitFor();
  await page.route('**/my-versions',route=>route.fulfill({status:403,json:{ok:false,error:'已取消授权'}}));
  await page.getByRole('button',{name:'刷新版本'}).click();
  await page.locator('.workbench-version-notice').getByText(/已清除上次读取的内容/).waitFor();
  assert.equal(await page.locator('.workbench-version-story,.wb-queue-row').count(),0);
  assert.equal(await queue.locator('input').inputValue(),'');
  await nav.getByRole('button',{name:'我的工作台'}).click();
  await queue.getByText(/已清除上次读取的内容/).waitFor();
  assert.equal(await queue.locator('a').count(),0);
});

const storyItem = () => ({
  id:'654', title:'晒单激励', status:'todo', command_configured:true,
  link:'https://project.feishu.cn/team/story/detail/654',
  steps:[{phase:'design',label:'测试用例设计',status:'todo',mine:true},
    {phase:'review',label:'测试用例评审',status:'waiting',mine:true}],
});
const storyVersion = (item = storyItem(), id = '23', title = '家庭 V2.0.6') => ({
  id, project:'team-opaque-key', title, requirements:[item],
});

test('companion opens only a matching story, even after another workflow, without submitting a report', async t => {
  const item = storyItem();
  const {page,nav} = await open(t,{initialWorkflow:'ui_schedules',versionResponses:[[storyVersion(item)]],
    search:'?workbench_view=home&version_report=https://project.feishu.cn/team/version/detail/23#qa-story=team/654/23'});
  await page.getByRole('heading',{name:item.title}).waitFor();
  assert.equal(await page.locator(':focus').innerText(),item.title);
  assert.equal(await nav.getByRole('button',{name:'需求与发版'}).getAttribute('aria-current'),'page');
  assert.equal(await page.evaluate(()=>performance.getEntriesByType('resource').some(r=>r.name.endsWith('/command'))),false);
  const writes = [];
  page.on('request',req=>{if(req.method()==='POST') writes.push(req.url());});
  await nav.getByRole('button',{name:'我的工作台'}).click();
  const input = page.getByRole('textbox',{name:'输入需求测试指令'});
  await input.fill(item.link+'?share=1');
  await page.getByRole('button',{name:'查看进度',exact:true}).click();
  await page.getByRole('heading',{name:item.title}).waitFor();
  assert.deepEqual(writes,[]);
});

test('companion keeps collisions separate and never guesses a project or a missing version', async t => {
  const item = storyItem();
  const other = {...item, title:'同编号不同项目',link:item.link.replace('/team/', '/other/')};
  const {page} = await open(t,{versionResponses:[[storyVersion(item),storyVersion(item,'22','家庭 V2.0.5'),
    {...storyVersion(other,'88'),project:'other'}]], search:'?workbench_view=home#qa-story=team/654'});
  const queue = page.locator('.wb-queue');
  await queue.getByText(/关联了多个版本/).waitFor();
  assert.equal(await queue.locator('.wb-queue-row').count(),2);
  assert.equal(await queue.getByText(other.title).count(),0);
  const box = queue.getByRole('searchbox');
  await box.fill('#qa-story=team/654/99');
  await queue.getByText(/未找到这条需求/).waitFor();
  await box.fill('https://project.feishu.cn.evil.example/team/story/detail/654');
  await queue.getByText(/完整需求链接/).waitFor();
  await box.fill(item.link);
  await queue.getByRole('button',{name:/V2.0.5/}).click();
  assert.equal(await page.getByRole('button',{name:/家庭 V2.0.5/}).getAttribute('aria-pressed'),'true');
});

test('companion follow-up and handover distinguish mobile results, incomplete evidence, and personal completion', async t => {
  const item = {...storyItem(), status:'done', steps:storyItem().steps.map(s=>({...s,status:'done'})),
    runs:[{platform:'android',version:'2.0.6',batches:{smoke:{id:'uib_'+'1'.repeat(32),status:'preflight_blocked'}}},
      {platform:'ios',version:'2.0.5',batches:{regression:{id:'uib_'+'2'.repeat(32),status:'passed'}}}]};
  const {page} = await open(t,{width:390, versionResponses:[[storyVersion(item)]]});
  await page.getByRole('button',{name:/需要跟进/}).click();
  await page.locator('.wb-queue-row').click();
  await page.getByText('整理进度发给同事').click();
  const field = page.getByRole('textbox',{name:'可复制的需求进度'});
  const summary = await field.inputValue();
  assert.match(summary,/Android · 冒烟 预检受阻，业务未执行，回归 暂无本版记录/);
  assert.match(summary,/iOS · 冒烟 暂无本版记录，回归 暂无本版记录/);
  assert.match(summary,/QA 报告 · 未确认回写/);
  assert.match(summary,/#qa-story=team\/654\/23$/);
  assert.doesNotMatch(summary,/2\.0\.5|uib_|已回写飞书/);
  await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:undefined,configurable:true}));
  await page.getByRole('button',{name:'复制进度'}).click();
  assert.equal(await field.evaluate(el=>el.selectionEnd-el.selectionStart),summary.length);
  assert.equal(await page.locator('.ui-practice-page').evaluate(el=>el.scrollWidth>el.clientWidth+1),false);
});

test('companion routes a pending review to existing cases and never restarts design', async t => {
  const item = storyItem();
  item.steps[0].status='done';
  item.steps[1].status='todo';
  item.agiletc_url='http://qa-agiletc.gongfudou.com/caseManager/3/10/undefined/0';
  const {page} = await open(t,{search:'?workbench_view=requirements',versionResponses:[[storyVersion(item)]]});
  const next = page.getByRole('region',{name:'下一步'});
  assert.equal(await next.getByRole('link',{name:'查看待评审用例'}).getAttribute('href'),item.agiletc_url);
  assert.equal(await next.getByRole('button').count(),0);
  assert.equal(await next.getByRole('link',{name:/评审节点/}).getAttribute('href'),item.link);
});

test('companion requires one assigned review and a separate confirmation before automatic follow-up', async t => {
  const item = storyItem();
  const unassigned = {...storyItem(), id:'655',title:'未分配',link:item.link.replace('654','655')};
  unassigned.steps[1].mine = false;
  const {page} = await open(t,{width:390,search:'?workbench_view=requirements',
    versionResponses:[[{...storyVersion(),requirements:[item,unassigned]}]]});
  await page.getByRole('heading',{name:'未分配'}).waitFor();
  assert.equal(await page.getByRole('button',{name:'提交需求全流程'}).count(),1);
  const id = 'a'.repeat(64);
  const posts = [];
  let release;
  const wait = new Promise(resolve=>{release=resolve;});
  await page.route('**/requirement-design/command',async route=>{
    posts.push(route.request().postDataJSON());
    await wait;
    await route.fulfill({json:{ok:true,id:'a'.repeat(64),full_lifecycle:true,status:'queued'}});
  });
  const start = page.getByRole('button',{name:'提交需求全流程'});
  await start.click();
  const dialog = page.getByRole('dialog',{name:'确认自动跟进这条需求'});
  await dialog.getByText(/启动真机冒烟/).waitFor();
  await dialog.getByText(/同步运行本版已确认的 QA 接口用例/).waitFor();
  assert.equal(await dialog.evaluate(el=>el.scrollWidth>el.clientWidth+1),false);
  await dialog.getByRole('button',{name:'取消'}).click();
  assert.deepEqual(posts,[]);
  await start.click();
  await dialog.getByRole('button',{name:'确认自动跟进'}).click();
  await page.getByText('正在提交需求全流程…').waitFor();
  assert.equal(await page.getByRole('button',{name:'生成并同步用例'}).first().isDisabled(),true);
  release();
  await page.getByRole('link',{name:'查看用例任务'}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('requirement_command'),id);
  assert.deepEqual(posts,[{command:item.link,version_case_design:'23',full_lifecycle:true}]);
});

test('companion feature finder uses the existing workflows and keeps a pending input', async t => {
  const {page} = await open(t,{width:390});
  const input = page.getByRole('textbox',{name:'输入需求测试指令'});
  await input.fill('准备中的需求');
  await page.getByRole('button',{name:'找功能'}).click();
  const finder = page.getByRole('dialog',{name:'找功能'});
  const search = finder.getByRole('searchbox');
  await search.fill('闪退');
  await finder.getByRole('button',{name:/稳定性/}).waitFor();
  await search.fill('发版 总结');
  await search.press('Enter');
  assert.equal(await input.inputValue(),'准备中的需求');
  await page.getByRole('button',{name:'找功能'}).click();
  await finder.getByRole('searchbox').fill('安装包');
  await finder.getByRole('button',{name:/发包验收/}).click();
  await page.getByRole('heading',{name:/发包验收/}).first().waitFor();
});

test('平台导航从 API 正确返回，保留输入，并且只指向本次正式调度的异常尝试', async t => {
  const batch = 'uib_' + 'a'.repeat(32);
  const other = 'uib_' + 'b'.repeat(32);
  const calls = [];
  const {page} = await open(t, {initialWorkflow: 'ui_start', search: '?workbench_view=home', scheduleCalls: calls,
    schedules: [
      {platform: 'android', last_run: {date:'2026-12-14', state:'failed', counts:{passed:42,failed:1},
        batches:[{batch_id:batch}], failures:[{batch_id:other,attempt_id:'wrong'}, {batch_id:batch,attempt_id:'attempt_2'}]}},
      {platform: 'ios', last_run: {date:'2026-12-13',state:'blocked',reason:'设备未就绪',
        batches:[],failures:[{batch_id:other,attempt_id:'wrong'}]}},
    ]});
  const rail=page.getByRole('navigation',{name:'平台导航'});
  const entry=name=>rail.getByRole('button',{name,exact:true});
  const input=page.getByRole('textbox',{name:'输入需求测试指令'});
  await input.fill('待确认的需求');
  assert.equal(await entry('我的工作台').getAttribute('aria-current'),'page');
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('midscene_active_workflow')),'ai_practice');
  assert.equal(new URL(page.url()).search,'');
  await entry('每日回归').click();
  await page.getByRole('heading',{name:'最近一次正式调度'}).waitFor();
  assert.equal(await entry('每日回归').getAttribute('aria-current'),'page');
  const rows=page.locator('.desk-daily .desk-run');
  await rows.nth(1).waitFor();
  assert.match(await rows.first().innerText(),/Android[\s\S]*2026-12-14[\s\S]*通过 42 · 失败 1/);
  assert.equal(await rows.first().locator(".wi-track").count(),1);
  assert.match(await rows.nth(1).innerText(),/iOS[\s\S]*2026-12-13[\s\S]*执行受阻[\s\S]*设备未就绪/);
  assert.equal(await rows.locator('a').count(),1);
  assert.equal(await rows.getByRole('link',{name:'查看首个异常尝试'}).getAttribute('href'),
    '?ui_batch='+batch+'&ui_origin=schedule&ui_attempt=attempt_2');
  await entry('执行记录').click();
  await page.getByRole('heading',{name:'查看执行记录'}).waitFor();
  await entry('失败与缺陷').click();
  await page.getByRole('heading',{name:'排查与复测'}).waitFor();
  await entry('测试报告').click();
  await page.getByRole('heading',{name:'按范围找报告'}).waitFor();
  assert.equal(await page.locator('a[href="/api-test/#/reports"]:visible').count(),1);
  assert.equal(await page.locator('.desk-panel [data-wb-destination="ui_reports"]:visible').count(),1);
  await entry('我的工作台').click();
  assert.equal(await input.inputValue(),'待确认的需求');
  assert.equal(await rail.locator('[aria-current=page]').count(),1);
  assert.ok(calls.length>0 && calls.every(method=>method==='GET'));
});

test('手机版导航可以退出，区分调度记录不可见与尚未执行', async t => {
  const {page}=await open(t,{width:390,configure:false,schedules:[
    {platform:'android',last_run:{state:'restricted',reason:'不应展示的原因'}},{platform:'ios',last_run:null},
  ]});
  const toggle=page.getByRole('button',{name:'全部导航'});
  const menu=page.getByRole('navigation',{name:'平台导航'});
  await toggle.click();
  assert.equal(await toggle.getAttribute('aria-expanded'),'true');
  await page.keyboard.press('Escape');
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  assert.equal(await toggle.evaluate(el=>document.activeElement===el),true);
  await toggle.click();
  await menu.getByRole('button',{name:'每日回归',exact:true}).click();
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  await page.locator('.desk-daily .desk-run').nth(1).waitFor();
  const text=await page.locator('.desk-daily .desk-runs').innerText();
  assert.match(text,/无权查看本轮结果/);
  assert.match(text,/暂无正式调度记录/);
  assert.doesNotMatch(text,/不应展示的原因|失败|通过/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

test('API 只读账号不会请求真机调度，也看不到无权访问的入口', async t => {
  const scheduleCalls=[];
  const {page}=await open(t,{access:['api.view'],scheduleCalls,configure:false});
  const rail=page.getByRole('navigation',{name:'平台导航'});
  await rail.getByRole('button',{name:'每日回归',exact:true}).click();
  assert.equal(await page.locator('.desk-runs').count(),0);
  for(const name of ['需求与发版','失败与缺陷','真机测试','UI 用例库']) {
    assert.equal(await rail.getByRole('button',{name,exact:true}).count(),0);
  }
  assert.deepEqual(scheduleCalls,[]);
});

test('工作台选版本后只打开对应需求，功能搜索能定位排查入口', async t => {
  const versions=[storyVersion({...storyItem(),title:'新版本的需求'},'26','家庭 V2.0.8'),storyVersion()];
  const {page}=await open(t,{versionResponses:[versions]});
  const writes=[];
  page.on('request',r=>{if (r.method()!=='GET') writes.push(r.method());});
  const picker=page.getByRole('combobox',{name:'选择要查看的版本'});
  await picker.selectOption({label:'家庭 V2.0.6'});
  await page.getByRole('button',{name:'查看本版需求'}).click();
  await page.getByRole('heading',{name:'晒单激励',exact:true}).waitFor();
  assert.equal(await page.locator('.workbench-version-tile[aria-pressed=true]').getAttribute('data-version'),'team-opaque-key:23');
  assert.equal(await page.getByRole('heading',{name:'新版本的需求',exact:true}).count(),0);
  await page.getByRole('button',{name:'找功能'}).click();
  const finder=page.getByRole('dialog',{name:'找功能'});
  await finder.getByRole('searchbox').fill('失败与缺陷');
  await finder.getByRole('button',{name:/失败与缺陷/}).click();
  await page.getByRole('heading',{name:'排查与复测'}).waitFor();
  assert.deepEqual(writes,[]);
});

test('每日回归在本轮下列出各阶段报告和失败尝试，主页保持精简', async t=>{
  const first='uib_'+'1'.repeat(32), second='uib_'+'2'.repeat(32), ios='uib_'+'3'.repeat(32);
  const {page}=await open(t,{width:390,configure:false,schedules:[
    {platform:'android',next_run_at:'2026-12-14T21:00:00Z',last_run:{
      state:'passed',date:'2026-12-14',counts:{passed:43},
      batches:[{batch_id:first,label:'冒烟'},{batch_id:second,label:'功能回归'},{batch_id:'bad',label:'异常来源'}]}},
    {platform:'ios',next_run_at:'2026-12-14T14:00:00Z',last_run:{
      state:'stopped',date:'2026-12-13',counts:{failed:3},reason:'冒烟未达到继续条件',
      batches:[{batch_id:ios,label:'冒烟'}],
      failures:[{batch_id:first,attempt_id:'other',name:'其他批次'},
        {batch_id:ios,attempt_id:'try1',name:'打印记录查看',status:'failed'},
        {batch_id:ios,attempt_id:'try2',name:'个人导入文件保存期限',status:'failed'},
        {batch_id:ios,attempt_id:'bad/query',name:'个人作品',status:'failed'}]}}
  ]});
  const rail=page.getByRole('navigation',{name:'平台导航'});
  await page.getByRole('button',{name:'全部导航'}).click();
  await rail.getByRole('button',{name:'每日回归',exact:true}).click();
  const rows=page.locator('.desk-daily .desk-run');
  await rows.nth(1).waitFor();
  assert.match(await rows.first().innerText(),/下次执行 12\/15 05:00/);
  assert.equal(await rows.first().getByRole('link',{name:'功能回归报告'}).getAttribute('href'),
    '?ui_batch='+second+'&ui_origin=schedule');
  assert.match(await rows.nth(1).innerText(),/下次执行 12\/14 22:00/);
  await rows.nth(1).locator('summary').click({timeout:2000});
  assert.equal(await rows.nth(1).getByRole('link',{name:/个人导入文件保存期限/}).getAttribute('href'),
    '?ui_batch='+ios+'&ui_origin=schedule&ui_attempt=try2');
  assert.equal(await rows.nth(1).getByRole('link',{name:/个人作品/}).count(),0);
  assert.doesNotMatch(await rows.allInnerTexts().then(list=>list.join('')),/其他批次|异常来源/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.getByRole('button',{name:'全部导航'}).click();
  await rail.getByRole('button',{name:'我的工作台',exact:true}).click();
  await page.locator('[data-workbench-view=home] .desk-run').first().waitFor();
  assert.equal(await page.locator('.desk-run summary:visible').count(),0);
});

test('版本报告预览动作标明范围，改回普通指令后恢复计划预览，均不自动提交',async t=>{
  const writes=[];
  const {page}=await open(t,{writes});
  const input=page.getByRole('textbox',{name:'输入需求测试指令'});
  await input.fill('生成版本测试报告：https://project.feishu.cn/demo/story/detail/12345');
  assert.equal(await page.getByRole('button',{name:'预览版本报告',exact:true}).count(),1);
  await input.fill('查看进度');
  assert.equal(await page.getByRole('button',{name:'预览计划',exact:true}).count(),1);
  assert.deepEqual(writes,[]);
});

test('每日回归仅在进入页面时核对提前结束的冒烟报告，只解释本批次的对应尝试',async t=>{
  const batch='uib_'+'d'.repeat(32), reads=[];
  const why='环境预检阻塞：iPhone 前台应用不匹配。业务冒烟未执行。';
  const schedules=[{platform:'ios',last_run:{state:'stopped',date:'2026-12-13',counts:{failed:1},
    reason:'冒烟未达到继续条件',batches:[{label:'冒烟',batch_id:batch}],
    failures:[{batch_id:batch,attempt_id:'first',status:'failed',name:'打印记录'}]}}];
  const {page}=await open(t,{schedules,scheduledReport:(method,path)=>{
    reads.push([method,path]);
    return {ok:true,report:{status:'ready',snapshot:{ui_batch_id:batch,
      attempts:[{status:'failed',platform:'ios',attempt_id:reads.length===1?'first':'other',result:{stderr:why}}],
      presentation:{conclusion_status:'failed',case_count:1,attempt_count:1,passed_count:0,concerns:['打印记录（苹果系统）：未通过。'+why]}}}};
  }});
  const row=page.locator('.desk-run').first();await row.waitFor();
  assert.deepEqual(reads,[]);
  await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:'每日回归',exact:true}).click();
  await row.getByText(/前台应用不匹配。业务冒烟未执行/).waitFor({timeout:1900});
  assert.deepEqual(reads,[['GET','/api/ui-executions/'+batch+'/report']]);
  assert.match(await row.innerText(),/预检受阻/);
  await page.getByRole('button',{name:'刷新真机结果'}).click();
  await row.getByText('冒烟未达到继续条件',{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('.desk-run')?.getAttribute('aria-busy')==='false');
  assert.equal(reads.length,2);
  assert.doesNotMatch(await row.innerText(),/前台应用不匹配/);
});

for(const canApi of [true,false])test('版本核对能在未展开需求时直达异常，筛选缺失端且不跨版本计入 · '+(canApi?'含接口':'仅真机'),async t=>{
  const batch = (d,status)=>({id:'uib_'+d.repeat(32),status,settled:true,archived:true});
  const stories=[
    {id:'101',title:'多色线盒',status:'done',required_platforms:['ios','android'],runs:[
      {platform:'android',version:'2.0.6',batches:{smoke:batch('a','passed'),regression:batch('b','failed')}},
      {platform:'ios',version:'2.0.5',batches:{smoke:batch('c','passed')}}]},
    {id:'102',title:'切片软件',status:'waiting',required_platforms:['windows'],commands:{design_cases:{status:'awaiting_figma'}}},
    {id:'103',title:'晒单激励',status:'waiting',required_platforms:['ios'],runs:[
      {platform:'ios',version:'2.0.6',batches:{smoke:batch('d','passed'),regression:batch('e','passed')}}]},
  ];
  const {page}=await open(t,{search:'?workbench_view=requirements',access:canApi?['ui.view','api.view']:['ui.view'],
    versionResponses:[[{project:'example',id:'23',title:'家庭 V2.0.6',requirements:stories}]]});
  const writes=[];
  page.on('request',r=>{if(r.method()!=='GET')writes.push(r.url())});
  const pane=page.locator('.workbench-version-detail');
  await pane.locator('h4').first().waitFor();
  const summary=pane.locator('.wb-review-strip').first();
  assert.equal(await summary.isVisible(),true);
  assert.match(await summary.locator('.wb-review-end').filter({hasText:'iOS'}).innerText(), /iOS\s*无本版记录/);
  assert.equal(await summary.getByRole('link',{name:'查看 Android 回归失败原因'}).getAttribute('href'),'?ui_batch=uib_'+'b'.repeat(32));
  assert.equal(await summary.getByRole('link',{name:'Android 回归 失败'}).getAttribute('href'),'?ui_batch=uib_'+'b'.repeat(32));
  assert.equal(await summary.locator('a[href*="uib_ccccc"]').count(),0);
  await pane.getByRole('button',{name:canApi?'证据待补 2 条':'证据待补 1 条'}).click();
  assert.deepEqual(await pane.locator('h4').allTextContents(),canApi?['多色线盒','晒单激励']:['多色线盒']);
  if(canApi){
    await pane.getByRole('button',{name:'需跟进 3 条'}).click();
    const ios=pane.locator('.workbench-version-story').filter({hasText:'晒单激励'}).locator('.wb-review-strip');
    assert.match(await ios.innerText(),/未见本版联测记录/);
    assert.match(await ios.innerText(),/核对本版接口范围和联测记录/);
  } else {
    assert.doesNotMatch(await pane.innerText(),/联测|接口|API/);
    assert.equal(await pane.getByRole('button',{name:'需跟进 2 条'}).count(),1);
  }
  await pane.getByRole('button',{name:'全部需求 3 条'}).click();
  await pane.getByRole('searchbox').fill('切片');
  assert.deepEqual(await pane.locator('h4').allTextContents(),['切片软件']);
  assert.doesNotMatch(await pane.locator('article').innerText(),/Android|iOS/);
  await pane.getByRole('searchbox').fill('');
  await page.setViewportSize({width:390,height:844});
  assert.ok(await pane.locator('.wb-review-strip').first().evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  assert.deepEqual(writes,[]);
});


test('版本冲突在结论显示，单端通过与报告回写互相独立', async t => {
  const id='a'.repeat(64);
  const phase={status:'passed',archived:true};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,qaReport:{
    id,title:'分端版本核对',status:'qa_report_incomplete',qa_report:{
      planning_version_id:'102',accepted:false,build_version_conflict:true,execution_source_conflict:true,
      platforms:[{platform:'android',version:'2.0.6',smoke:phase,regression:phase},
        {platform:'ios',version:'2.0.5',smoke:phase,regression:phase}],
    }
  }});
  const verdict=page.locator('.workbench-qa-verdict');
  await verdict.waitFor();
  assert.match(await verdict.innerText(),/安装包版本不一致/);
  assert.match(await verdict.innerText(),/原任务与发包记录不一致/);
  assert.equal(await page.locator('.workbench-qa-platforms article').count(),2);
  assert.equal(await page.locator('.workbench-qa-platforms [data-phase-result=passed]').count(),4);
  assert.match(await verdict.innerText(),/暂无飞书回写回执/);
  assert.match(await verdict.innerText(),/尚未达标/);
});

test('发布前核对只列本人范围，一键定位指定需求，刷新失败后清除旧清单',async t=>{
  const version={project:'example',id:'23',title:'智小白3D-V2.0.6',requirements:[
    {id:'221',title:'入口显示',status:'done',steps:[{mine:true,phase:'design',status:'done'}],required_platforms:['ios']},
    {id:'222',title:'展示优化',status:'waiting',steps:[{mine:true,phase:'smoke',status:'waiting'}],
      required_platforms:['android'],commands:{design_cases:{full_lifecycle:true,lifecycle_status:'awaiting_qa_build'}}}]};
  const {page}=await open(t,{search:'?workbench_view=requirements',versionResponses:[[version]]});
  const writes=[];
  page.on('request',r=>{if(r.method()!=='GET')writes.push(r.url())});
  const pane=page.locator('.workbench-version-detail');
  const check=pane.getByRole('button',{name:'发布前核对',exact:true});
  await check.click();
  const panel=pane.locator('.wb-release-review');
  assert.match(await panel.innerText(),/仅含我负责的 2 条需求/);
  assert.match(await panel.innerText(),/iOS 冒烟.*iOS 回归/);
  assert.match(await panel.innerText(),/等待 QA 测试包/);
  await panel.getByRole('button',{name:'定位 入口显示'}).click();
  assert.equal(await pane.locator('h4').first().textContent(),'入口显示');
  await check.click();
  await panel.getByRole('button',{name:'整理核对清单'}).click();
  const output=panel.getByRole('textbox');
  assert.match(await output.inputValue(),/发布前核对/);
  await page.setViewportSize({width:390,height:844});
  assert.ok(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  await page.route('**/my-versions',r=>r.fulfill({status:500,json:{ok:false}}));
  await page.getByRole('button',{name:'刷新版本'}).click();
  await page.locator('.workbench-version-notice').getByText(/刷新失败/).waitFor();
  assert.equal(await pane.locator('.wb-release-review').count(),0);
  assert.equal(await page.getByText(/你可以核对并接受剩余缺口/).count(),0);
  assert.ok(await check.isDisabled());
  assert.deepEqual(writes,[]);
});


test('发布前核对在部分读取、时间缺失和权限撤销时停用，恢复后仅展示新清单',async t=>{
  const data={project:'example',id:'23',title:'家庭 V2.0.6',requirements:[{
    id:'45',title:'原需求',status:'done',required_platforms:['ios'],steps:[{mine:true,status:'done',phase:'qa'}]}]};
  const {page}=await open(t,{search:'?workbench_view=requirements',versionResponses:[[data]]});
  const pane=page.locator('.workbench-version-detail');
  const check=pane.getByRole('button',{name:'发布前核对',exact:true});
  const refresh=page.getByRole('button',{name:'刷新版本'});
  await check.click();
  await pane.locator('.wb-release-review').waitFor();
  const payload={ok:true,status:'ready',checked_at:1797225720000,versions:[data]};
  let status=200;
  await page.route('**/my-versions',r=>r.fulfill({status,json:payload}));
  const reload=async()=>{
    const loaded=page.waitForResponse(r=>r.url().endsWith('/my-versions'));
    await refresh.click();
    await loaded;
    await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='刷新版本'&&!b.disabled));
  };
  for(const [state,time] of [['partial',1797225720000],['ready',null]]){
    payload.status=state;
    payload.checked_at=time;
    await reload();
    assert.ok(await check.isDisabled());
    assert.equal(await pane.locator('.wb-release-review').count(),0);
  assert.equal(await page.getByText(/你可以核对并接受剩余缺口/).count(),0);
  }
  payload.checked_at=1797225790000;
  data.requirements[0].title='更新后的需求';
  await reload();
  await check.click();
  assert.match(await pane.locator('.wb-release-review').innerText(),/更新后的需求/);
  status=403;payload.ok=false;
  await reload();
  assert.equal(await page.locator('.wb-release-review,.wb-review-toggle').count(),0);
});

test('首页与每日回归沿用同一预检受阻计数，直达原始尝试',async t=>{
  const batch='uib_'+'4'.repeat(32), reason='预检受阻 3 次，业务执行 0 条，后续回归未启动。登录前未能确认正式环境，请在 App 内核对测试和 H5 预发开关。';
  const run={date:'2026-12-13',state:'blocked',reason,preflight_count:3,counts:{blocked:3},
    batches:[{batch_id:batch,label:'冒烟'}],failures:[1,2,3].map(n=>({
      batch_id:batch,attempt_id:'guard-'+n,name:'预检样例 '+n,reason:'核对设备 '+n,status:'blocked',raw_status:'failed'}))};
  const methods=[];
  const {page}=await open(t,{configure:false,schedules:[{platform:'ios',target:{platform:'ios',runner_id:'mac',device_id:'phone'},cases:[],time:'22:00',last_run:run}],scheduleCalls:methods});
  const writes=[];
  page.on('request',req=>{if(req.method()!=='GET')writes.push(req.method());});
  for(const mode of ['我的工作台','每日回归']){
    await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:mode,exact:true}).click();
    const row=page.locator('.desk-run:visible').filter({hasText:'iOS'}).first();
    await row.getByText(reason,{exact:true}).waitFor();
    assert.doesNotMatch(await row.innerText(),/失败 3/);
    assert.equal(await row.getByRole('link',{name:'查看首个异常尝试'}).getAttribute('href'),
      '?ui_batch='+batch+'&ui_origin=schedule&ui_attempt=guard-1');
  }
  await page.getByRole('button',{name:'查看 UI 定时回归'}).click();
  const details = page.locator('.schedule-latest').filter({hasText:reason});
  await details.getByText(reason,{exact:true}).waitFor();
  assert.match(await details.locator('.schedule-counts').innerText(),/受阻\s*3/);
  assert.equal(await details.locator('[data-outcome="failed"]').count(),0);
  const alerts = details.locator('.schedule-failure-row');
  assert.equal(await alerts.count(),3);
  for (let i=0;i<3;i++) {
    assert.match(await alerts.nth(i).innerText(),/受阻/);
    assert.equal(await alerts.nth(i).locator('small').innerText(),'核对设备 '+(i+1));
    assert.equal(await alerts.nth(i).getAttribute('href'), '?ui_batch='+batch+'&ui_attempt=guard-'+(i+1)+'&ui_origin=schedule');
  }
  assert.ok(methods.length>0 && methods.every(method=>method==='GET'));
  assert.deepEqual(writes,[]);
});


test('归档后从需求、问题、复测和版本入口始终指向签收时的报告',async t=>{
  const id='b'.repeat(64),batch='uib_'+'c'.repeat(32),revision='a'.repeat(64);
  const url='?ui_batch='+batch+'&report_revision='+revision;
  const phase={id:batch,status:'failed',settled:true,archived:true,report_revision:revision,
    concerns:[{status:'failed',title:'海报保存',attempt_id:'try_2'}]};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,qaReport:{
    id,title:'勋章',status:'qa_report_incomplete',retest_batch:batch,verified_retest_attempt:'try_3',
    report_revision:revision,qa_report:{planning_version_id:'102',accepted:false,platforms:[
      {platform:'android',version:'2.0.8',build:'543',smoke:{status:'passed'},regression:phase}
    ]}}});
  const href=async name=>page.getByRole('link',{name,exact:true}).getAttribute('href');
  assert.equal(await href('查看执行证据'),url);
  assert.equal(await href('查看原始批次'),url+'&ui_attempt=try_2');
  assert.equal(await href('查看原断言复测证据'),url+'&ui_attempt=try_3');
});

test('版本矩阵和展开清单指向同一归档，错误的版本不能退回最新报告',async t=>{
  const id='uib_'+'9'.repeat(32),revision='f'.repeat(64);
  const phase={id,status:'passed',settled:true,archived:true,report_revision:revision};
  const entry={verified:1,missing:0,unverified:0,incomplete:0},missing={...entry,verified:0,missing:1};
  const versionReport={title:'智小白3D-V2.0.8',case_count:1,defects:{status:'ready',count:0},
    conclusion:{verdict:'待确认',title:'测试完成',note:'复核中',pending:[]},
    requirements:[{id:'7',title:'勋章',cases:{status:'ready',count:1},acceptance:{stage:'完成'}}],
    execution:{target:'2.0.8',summary:{android:{smoke:entry,regression:entry},ios:{smoke:missing,regression:missing}},
      coverage:{7:{android:{version:'2.0.8',build:'543',references:[],phases:{
        smoke:phase,regression:{...phase,report_revision:'malformed&ui_batch=other'}}},
        ios:{references:[],phases:{smoke:{status:'missing'},regression:{status:'missing'}}}}}}};
  const {page}=await open(t,{versionReport,search:'?workbench_view=home&version_report='+
    encodeURIComponent('https://project.feishu.cn/example/version/detail/7179594649')});
  await page.getByText('按需求查看证据与缺口',{exact:true}).click();
  const links=page.locator('a[href^="?ui_batch='+id+'"]');
  assert.deepEqual(await links.evaluateAll(els=>els.map(a=>a.getAttribute('href'))),
    Array(2).fill('?ui_batch='+id+'&report_revision='+revision));
  await page.getByText(/归档版本无效/).first().waitFor();
});

test('joint API failure stays visible in a phone report with an exact execution link', async t => {
  const id='c'.repeat(64), api='abc12345-0000-1111-2222-0123456789ab';
  const {page}=await open(t,{width:390,search:'?workbench_view=home&requirement_command='+id,
    qaReport:{id,status:'qa_report_incomplete',title:'联测样例',qa_report:{planning_version_id:'102',accepted:false,
      platforms:[{platform:'android',version:'2.0.8',smoke:{status:'passed'},regression:{status:'passed'}}],
      joint_api:{status:'api_failed',api_execution_id:api,api_evidence_verified:true,
        api_cases:[{name:'权益有效期',status:'FAILED'},{name:'详情',status:'PASSED'}]}}}});
  await page.getByRole('heading',{name:'QA 验收报告'}).waitFor();
  const section=page.locator('[data-joint-api]');
  assert.match(await section.innerText({timeout:1100}),/接口回归.*失败/);
  assert.match(await section.innerText(),/通过 1.*失败 1/);
  assert.match(await section.textContent(),/权益有效期/);
  assert.equal(await section.getByRole('link').getAttribute('href'),'/api-test/#/runs?executionId='+api);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

test('joint scope remains distinct from missing mobile evidence in version report',async t=>{
  const phase={verified:0,missing:0,not_applicable:1}, none={status:'not_applicable'};
  const ref={references:[],phases:{smoke:none,regression:none}};
  const api='af88fed3-0000-1111-2222-0123456789ab';
  const versionReport={title:'应用 V2.0.6',case_count:2,defects:{status:'ready',count:0},
    conclusion:{title:'待核对',verdict:'不通过',note:'接口失败',pending:[]},
    requirements:[{id:'1',title:'接口需求',cases:{count:2},acceptance:{stage:'未完成'}}],
    execution:{target:'2.0.6',summary:{android:{smoke:phase,regression:phase},ios:{smoke:phase,regression:phase}},
      api:{required:1,accepted:0,failed:1,missing:0},coverage:{1:{android:ref,ios:ref,api:{status:'failed',api_execution_id:api}}}}};
  const {page}=await open(t,{width:390,versionReport,search:'?workbench_view=home&version_report='+encodeURIComponent('https://project.feishu.cn/example/version/detail/23')});
  const matrix=page.getByRole('table',{name:'需求分端批次终态'});
  await matrix.waitFor();
  assert.equal(await matrix.getByText('不适用',{exact:true}).count(),4);
  assert.equal(await matrix.getByRole('link',{name:/接口回归.*失败/}).getAttribute('href'),'/api-test/#/runs?executionId='+api);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

const jointRequest = {
  id: 'f'.repeat(64), api_execution_id: 'abc12345-0000-1111-2222-0123456789ab',
  execution_case_id: '5020c53a-6b14-45e4-8129-df065d2ef151',
};
const defectDraft = {status:'ready', title:'领取次数错误', description:'同一账号再次领取\n<em>次数应保持为 1</em>',
  fingerprint: 'd'.repeat(64)};

async function openFailure(t, {width=1280, access, overrides, caseOverrides, replies=[]}={}) {
  const id = 'c'.repeat(64);
  const record = {
    name:'权益查询', status:'FAILED', execution_case_id:jointRequest.execution_case_id, assertions_checked:3,
    defect_eligible:true, failed_scenario_ids:['repeat'],
    scenarios:[
      {id:'first', title:'首次领取', kind:'normal', status:'PASSED', source_ref:'P1', expected:'成功领取'},
      {id:'repeat', title:'再次领取', kind:'idempotency', status:'FAILED', source_ref:'P2',
        precondition:'当天已领取', steps:['查看领取记录','核对领取次数'], expected:'领取次数仍为 1', assertion_path:'$.data.count'},
    ], ...caseOverrides,
  };
  const joint_api = {status:'api_failed', api_evidence_verified:true, api_job_id:jointRequest.id,
    api_execution_id:jointRequest.api_execution_id, api_scenario_coverage:{total:2,passed:1,failed:1,unverified:0},
    api_cases:[record], ...overrides};
  const {page} = await open(t, {width, access:access||['api.view','ui.view','platform.configure','ui.execute','platform.notify'],
    search:'?workbench_view=home&requirement_command='+id,
    qaReport:{id,status:'qa_report_incomplete',title:'联测样例',qa_report:{planning_version_id:'102',accepted:false,
      platforms:[{platform:'android',version:'2.0.8',smoke:{status:'passed'},regression:{status:'passed'}}],joint_api}}});
  const calls = [];
  await page.route('**/command/api-defect-*', async route => {
    const req=route.request();
    calls.push([req.method(),new URL(req.url()).pathname,req.postDataJSON()]);
    const reply=await replies.shift();
    return route.fulfill({json:{ok:true,...reply}});
  });
  const section=page.locator('[data-joint-api]');
  await section.waitFor();
  const button=name=>section.getByRole('button',{name,exact:true});
  return {page,section,button,calls};
}

test('joint scenario evidence and API defect confirmation use the original execution once on mobile', async t=>{
  const url = 'https://project.feishu.cn/example/bug/detail/123';
  const {page,section,button,calls}=await openFailure(t,{width:355,replies:[defectDraft,defectDraft,
    {status:'submitted',issue_id:123,issue_url:url}]});
  const text=await section.innerText();
  assert.match(text,/场景 2 项.*通过 1.*失败 1.*待核对 0/);
  assert.match(text,/再次领取/);
  assert.match(text,/重复操作/);
  for(const expected of ['当天已领取','查看领取记录','核对领取次数','领取次数仍为 1','$.data.count','P2']){
    assert.ok(text.includes(expected),expected);
  }
  assert.ok(text.indexOf('再次领取')<text.indexOf('首次领取'));
  assert.equal(calls.length,0);
  await button('预览飞书缺陷').click();
  await section.getByText(defectDraft.title).waitFor();
  assert.equal(await section.locator('em').count(),0);
  assert.ok((await section.textContent()).includes(defectDraft.description));
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await button('取消').click();
  const request=['POST','/api/platform/requirement-design/command/api-defect-preview',jointRequest];
  assert.deepEqual(calls,[request]);
  await button('预览飞书缺陷').click();
  await button('确认提交飞书缺陷').evaluate(el=>{el.click();el.click();});
  const issue=section.getByRole('link',{name:/飞书缺陷 #123/});
  await issue.waitFor();
  assert.equal(await issue.getAttribute('href'),url);
  assert.equal(await button('确认提交飞书缺陷').count(),0);
  assert.deepEqual(calls,[request,request,['POST','/api/platform/requirement-design/command/api-defect-submit',
    {...jointRequest,fingerprint:defectDraft.fingerprint}]]);
});

test('joint receipt query never creates an additional preview or links to another host',async t=>{
  const {section,button,calls}=await openFailure(t,{replies:[{...defectDraft,status:'receipt_unknown'},
    {status:'submitted',issue_id:321,issue_url:'https://project.feishu.cn@invalid.example/bug/detail/321'}]});
  await button('预览飞书缺陷').click();
  await button('核对飞书回执').click();
  await section.getByText(/飞书缺陷 #321/).waitFor();
  assert.equal(await section.locator('a[href*="invalid.example"]').count(),0);
  assert.equal(calls.length,2);
  assert.match(calls[1][1],/api-defect-recheck$/);
  assert.equal(calls[1][2].fingerprint,defectDraft.fingerprint);
  assert.equal(await section.getByRole('button').count(),0);
});

test('joint unverified evidence, cleanup and absent permissions cannot file issues',async t=>{
  for(const options of [
    {access:['api.view','ui.view','platform.configure']},
    {overrides:{api_evidence_verified:false}},
    {overrides:{api_job_id:''}},
    {caseOverrides:{status:'PASSED'}},
    {caseOverrides:{failed_scenario_ids:['first']}},
    {caseOverrides:{defect_eligible:false,failure_category:'cleanup'}},
    {caseOverrides:{assertions_checked:0}},
    {caseOverrides:{assertions_checked:undefined}},
    {overrides:{api_execution_source:'online_debug'}},
    {overrides:{pilot_only:true}},
  ]){
    const {section,calls}=await openFailure(t,options);
    assert.equal(await section.getByRole('button').count(),0);
    assert.equal(calls.length,0);
  }
});

test('joint proof changed while previewing cannot be confirmed with an obsolete fingerprint',async t=>{
  const {section,button,calls}=await openFailure(t,{replies:[defectDraft,{status:'unavailable'}]});
  await button('预览飞书缺陷').click();
  await button('确认提交飞书缺陷').click();
  await section.getByText(/重新预览/).waitFor();
  assert.equal(await button('确认提交飞书缺陷').count(),0);
  assert.equal(calls.length,2);
});

test('joint API design keeps every scenario and its gaps separate from execution, respecting api.view',async t=>{
  const id='a'.repeat(64), items=Array.from({length:21},(_,i)=>({
    id:'case-'+i,title:'权益记录'+i,kind:'boundary',source_ref:'P'+(i+1),status:i?'mapped':'unmapped',
    precondition:'已有领取记录',steps:['查看领取时间'],expected:'领取时间应在有效期内',
  }));
  const api_design={source_id:'b'.repeat(64), items,gaps:['未覆盖到期时间']};
  for (const view of [true,false]) {
    const {page}=await open(t,{width:375,search:'?workbench_view=home&requirement_command='+id,
      access:['ui.view','platform.configure',...(view?['api.view']:[])],
      pendingDesign:{id,title:'权益校验',status:'figma_design_synced',api_design}});
    await page.locator('.workbench-command-status').getByText(/权益校验/).waitFor();
    const card=page.locator('[data-api-design]');
    if (!view) {
      assert.equal(await card.count(),0);
      continue;
    }
    assert.match(await card.innerText(),/已关联 20.*待关联 1/);
    assert.match(await card.innerText(),/未覆盖到期时间/);
    assert.match(await card.innerText(),/不代表.*执行/);
    assert.equal(await card.getByText(/权益记录20/).isVisible(),false);
    await card.locator('summary').first().click();
    await card.getByText(/权益记录20/).first().click();
    assert.ok((await card.innerText()).includes('P21'));
    assert.ok((await card.innerText()).includes('领取时间应在有效期内'));
    const download = card.getByRole('link',{name:'下载接口场景清单'});
    const material = await download.evaluate(async el => JSON.parse(await (await fetch(el.href)).text()));
    assert.equal(material.material_source_id,api_design.source_id);
    assert.equal(material.scenarios.length,21);
    assert.equal(material.scenarios[0].baseline_id,'');
    assert.equal(material.scenarios[0].assertion_path,'');
    assert.equal(material.scenarios[20].id,'case-20');
    assert.ok(!('status' in material.scenarios[0]));
    assert.equal(await card.getByRole('button').count(),0);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  }
});

test('joint late preview after the task has changed cannot open an obsolete confirmation',async t=>{
  let finish;
  const {page,section,button}=await openFailure(t,{replies:[new Promise(resolve=>{finish=resolve;})]});
  const response=page.waitForResponse(r=>r.url().endsWith('/api-defect-preview'));
  await button('预览飞书缺陷').click();
  const initial=await section.elementHandle();
  await initial.evaluate(el=>el.remove());
  finish(defectDraft);
  await (await response).finished();
  assert.equal(await initial.evaluate(el=>el.textContent.includes('确认提交飞书缺陷')),false);
  assert.equal(await page.getByText(defectDraft.title).count(),0);
});

test('joint API evidence links to the exact failed request and excludes private actual values',async t=>{
  const data={id:'repeat',title:'再次领取',status:'FAILED',assertion_operator:'equals',assertion_expected:1};
  const {section}=await openFailure(t,{overrides:{api_scenario_coverage:{total:2,passed:0,failed:2,unverified:0}},
    caseOverrides:{failed_scenario_ids:['repeat','token'],scenarios:[
    {...data,assertion_actual:2},
    {...data,id:'token',title:'有效状态',assertion_actual:'never-expose-this'},
  ]}});
  assert.match(await section.innerText(),/实际.*2/);
  assert.doesNotMatch(await section.textContent(),/never-expose-this/);
  assert.equal(await section.getByRole('link',{name:'查看这条失败记录'}).getAttribute('href'),
    '/api-test/#/runs?executionId='+jointRequest.api_execution_id+'&executionCaseId='+jointRequest.execution_case_id);
});

function storyJointFixture(){
  const joint_api={status:'api_failed',api_evidence_verified:true,api_job_id:jointRequest.id,
    api_execution_id:jointRequest.api_execution_id,api_scenario_coverage:{total:2,passed:1,failed:1,unverified:0},
    api_cases:[{name:'当日领取次数',status:'FAILED',execution_case_id:jointRequest.execution_case_id,
      assertions_checked:2,defect_eligible:true,failed_scenario_ids:['repeat'],failure_category:'product_assertion',
      scenarios:[{id:'first',title:'首次领取',status:'PASSED',kind:'normal'},
        {id:'repeat',title:'重复领取不增加次数',status:'FAILED',kind:'idempotency',source_ref:'P2',
          steps:['重复提交一次'],expected:'次数为 1',assertion_path:'$.data.count'}]}]};
  return {...storyItem(),status:'blocked',required_platforms:['android','ios'],
    commands:{run_tests:{id:jointRequest.id,status:'joint_api_failed',updated_at:22,joint_required:true,joint_api},
      run_api_tests:{id:'e'.repeat(64),status:'api_passed',api_execution_type:'debug',api_evidence_verified:true,
        api_cases:[{status:'PASSED'}],api_execution_id:'00000000-0000-4000-8000-000000000002'}},
    runs:[{platform:'android',version:'2.0.6',build:'526',batches:{smoke:{
      id:'uib_'+'e'.repeat(32),status:'failed',settled:true,archived:true,report_status:'ready',
      case_counts:{passed:1,failed:1,blocked:0,incomplete:0,not_run:0},report_revision:'a'.repeat(64),
      executed_titles:['点击活动入口','重复领取'],concerns:[{title:'重复领取',status:'failed',attempt_id:'try_2'}]}}},
      {platform:'ios',version:'2.0.5',build:'241',batches:{smoke:{id:'uib_'+'2'.repeat(32),status:'passed'}}}]};
}

test('joint story selects the version, shows mobile gaps, and files only its exact API failure',async t=>{
  const item=storyJointFixture();
  const {page}=await open(t,{width:375,search:'?workbench_view=requirements',
    access:['ui.view','api.view','platform.notify'],versionResponses:[[storyVersion(item)]]});
  const calls=[];
  await page.route('**/command/api-defect-*',route=>{
    calls.push([new URL(route.request().url()).pathname.split('/').pop(),route.request().postDataJSON()]);
    return route.fulfill({json:{ok:true,...(calls.length===1?defectDraft:{status:'submitted',issue_id:123})}});
  });
  const row=page.locator('.workbench-version-detail .workbench-version-story').first();
  await row.locator('h4').waitFor();
  assert.equal(await row.locator('[data-joint-api]').count(),1);
  const area=row.locator('[data-joint-api]');
  assert.match(await area.innerText(),/重复领取不增加次数/);
  assert.match(await area.innerText(),/场景 2 项.*通过 1.*失败 1/);
  assert.match(await row.innerText(),/iOS · 暂无本版/);
  assert.match(await row.innerText(),/通过 1 · 失败 1/);
  assert.match(await row.innerText(),/点击活动入口/);
  assert.equal(await row.getByRole('link',{name:/查看失败证据.*重复领取/}).getAttribute('href'),
    '?ui_batch=uib_'+'e'.repeat(32)+'&report_revision='+'a'.repeat(64)+'&ui_attempt=try_2');
  assert.equal(await area.getByRole('link',{name:'查看这条失败记录'}).getAttribute('href'),
    '/api-test/#/runs?executionId='+jointRequest.api_execution_id+'&executionCaseId='+jointRequest.execution_case_id);
  assert.equal(await row.locator('.wb-api-reference').count(),1);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.equal(calls.length,0);
  await area.getByRole('button',{name:'预览飞书缺陷'}).click();
  await area.getByRole('button',{name:'确认提交飞书缺陷'}).click();
  await area.getByText(/飞书缺陷 #123/).waitFor();
  assert.deepEqual(calls,[['api-defect-preview',jointRequest],['api-defect-submit',{...jointRequest,fingerprint:defectDraft.fingerprint}]]);
});

test('joint story does not enable a stale API or ambiguous mobile defect and hides unavailable evidence',async t=>{
  const mismatch=storyJointFixture();
  mismatch.commands.run_tests.joint_api.api_job_id='b'.repeat(64);
  delete mismatch.runs[0].batches.smoke.report_revision;
  const debug=storyJointFixture();
  debug.id='655';debug.title='旧调试记录';
  delete debug.commands.run_tests;
  const third={...storyItem(),id:'656',title:'待关联的需求',commands:{}};
  const {page}=await open(t,{search:'?workbench_view=requirements',access:['ui.view','api.view','platform.notify'],
    versionResponses:[[{...storyVersion(),requirements:[mismatch,debug,third]}]]});
  const pane=page.locator('.workbench-version-detail');
  await pane.getByRole('button',{name:'展开 晒单激励'}).click();
  const story=pane.locator('article').filter({hasText:'晒单激励'}).first();
  assert.equal(await story.locator('a[href*="ui_attempt="]').count(),0);
  assert.equal(await pane.getByText('预览飞书缺陷').count(),0);
  assert.equal(await pane.getByText('重复领取不增加次数').count(),0);
  assert.equal(await pane.locator('a[href*="'+jointRequest.api_execution_id+'"]').count(),0);
  assert.match(await pane.innerText(),/未见本版联测记录/);
});

test('joint story view hides API fields without api.view',async t=>{
  const {page}=await open(t,{search:'?workbench_view=requirements',access:['ui.view'],
    versionResponses:[[storyVersion(storyJointFixture())]]});
  const pane=page.locator('.workbench-version-detail');
  await pane.locator('h4').waitFor();
  assert.equal(await pane.locator('[data-joint-api],.wb-api-reference,a[href*="executionId="]').count(),0);
  assert.equal(await page.getByText(/你可以核对并接受剩余缺口/).count(),0);
  assert.doesNotMatch(await pane.innerText(),/重复领取不增加次数|预览飞书缺陷|接口回归/);
});

test('joint story shows a three-part summary even for a single requirement and opens its failed assertion',async t=>{
  const item=storyJointFixture();
  const {page}=await open(t,{width:375,search:'?workbench_view=requirements',access:['ui.view','api.view'],
    versionResponses:[[storyVersion(item)]]});
  const row=page.locator('.workbench-version-detail .workbench-version-story').first();
  await row.locator('h4').waitFor();
  const strip=row.locator('.wb-review-strip');
  assert.equal(await strip.locator('.wb-review-end').count(),3);
  assert.match(await strip.innerText(),/Android[\s\S]+冒烟 失败[\s\S]+iOS[\s\S]+无本版记录[\s\S]+接口/);
  await strip.getByRole('button',{name:'查看接口失败详情'}).click();
  assert.equal(await page.evaluate(()=>document.activeElement.hasAttribute('data-joint-api')),true);
  assert.equal(await row.getByText('预览飞书缺陷').count(),0);
  assert.ok(await strip.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
});

test('joint story compact row opens the failure without collapsing or submitting and rejects ambiguous mobile attempts',async t=>{
  const item=storyJointFixture();
  item.runs[0].batches.smoke.concerns.push({...item.runs[0].batches.smoke.concerns[0]});
  const others=['655','656'].map(id=>({...storyItem(),title:'其他需求 '+id,id}));
  const {page}=await open(t,{search:'?workbench_view=requirements',access:['ui.view','api.view','platform.notify'],
    versionResponses:[[{...storyVersion(),requirements:[item,...others]}]]});
  const row=page.locator('.workbench-version-detail .workbench-version-story').filter({hasText:'晒单激励'}).first();
  await row.locator('h4').waitFor();
  const jump=row.getByRole('button',{name:'查看接口失败详情'});
  await jump.click();
  await jump.click();
  assert.equal(await row.getAttribute('data-collapsed'),'false');
  assert.equal(await row.locator('[data-joint-api]').count(),1);
  assert.equal(await row.locator('a[href*="ui_attempt="]').count(),0);
  assert.equal(await row.getByText('预览飞书缺陷').count(),1);
});

test('joint story full trace opens the same assertion and returns without using the standalone debug ID',async t=>{
  const item=storyJointFixture();
  const {page}=await open(t,{search:'?workbench_view=requirements',access:['ui.view','api.view','platform.notify'],
    versionResponses:[[storyVersion(item)]]});
  const writes=[];
  page.on('request',r=>{if (r.method()!=='GET') writes.push(new URL(r.url()).pathname);});
  const source=page.getByRole('button',{name:'查看测试全程',exact:true}).first();
  await source.click();
  const pane=page.locator('.trace-detail').first();
  await pane.locator('.trace-entries').waitFor();
  assert.match(await pane.locator('.trace-entries').innerText(),/需求接口回归/);
  await pane.getByRole('button',{name:/需求接口回归/}).click();
  const area=pane.locator('[data-joint-api]');
  assert.match(await area.innerText(),/重复领取不增加次数/);
  assert.equal(await area.getByText('预览飞书缺陷').count(),1);
  assert.equal(await pane.locator('a[href*="'+item.commands.run_api_tests.api_execution_id+'"]').count(),0);
  await pane.getByRole('button',{name:'返回原需求'}).click();
  assert.ok(await source.isVisible());
  assert.deepEqual(writes,[]);
});

test('原版本任务范围待核对时只显示可确认的原因，旧回执不会断言负责人变化',async t=>{
  const id='c'.repeat(64);
  const receipt={id,status:'version_design_scope_changed',full_lifecycle:true,lifecycle_status:'lifecycle_blocked'};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,pendingDesign:receipt});
  const status=page.locator('.workbench-command-status').first();
  await status.filter({hasText:/任务范围未核实/}).waitFor();
  assert.doesNotMatch(await status.innerText(),/负责人已变化|重新提交|version_design_scope_changed/);
  const known={...receipt,reason:'planning_version_ambiguous'};
  await page.route('**/requirement-design/command?id=*',route=>route.fulfill({json:{ok:true,...known}}));
  await page.reload();
  await status.filter({hasText:/多个规划版本/}).waitFor();
  assert.doesNotMatch(await status.innerText(),/planning_version_ambiguous|重新提交|负责人已变化/);
});

test('版本卡片和任务轮询都显示具体范围问题，停止继续轮询和重复提交',async t=>{
  const id='b'.repeat(64);
  const receipt={id,status:'version_design_scope_changed',reason:'design_owner_mismatch',full_lifecycle:true};
  const item=storyItem();
  const first={...item,commands:{design_cases:receipt}};
  const second={...item,id:'655',title:'测试轮询',link:item.link.replace('654','655')};
  const {page}=await open(t,{search:'?workbench_view=requirements',versionResponses:[[{...storyVersion(),requirements:[first,second]}]]});
  const target=title=>page.locator('.workbench-version-detail .workbench-version-story').filter({hasText:title});
  const card=target(item.title);
  await card.locator('h4').waitFor();
  assert.match(await card.innerText(),/同步账号.*负责人/);
  assert.doesNotMatch(await card.innerText(),/负责人已变化|重新提交|平台自动跟进中/);
  assert.equal(await card.getByRole('button',{name:'提交需求全流程'}).count(),0);
  const reads=[];
  const task='f'.repeat(64);
  await page.route('**/requirement-design/command*',route=>{
    const request=route.request();
    reads.push(request.method());
    const reply=request.method()==='POST'?{id:task,full_lifecycle:true,status:'queued'}:
      {...receipt,id:task,reason:'design_node_inactive'};
    return route.fulfill({json:{ok:true,...reply}});
  });
  await page.evaluate(()=>{
    const timer=window.setTimeout;
    window.pollTimers=[];
    window.setTimeout=(callback,delay,...args)=>{
      if(delay===7000)window.pollTimers.push(delay);
      return timer(callback,delay===1500?0:delay,...args);
    };
  });
  const next=target(second.title);
  await next.getByRole('button',{name:'提交需求全流程'}).click();
  await page.getByRole('button',{name:'确认自动跟进',exact:true}).click();
  await next.locator('[aria-live="polite"]').filter({hasText:/设计节点.*状态/}).waitFor();
  assert.equal(await next.getByRole('button',{name:'提交需求全流程'}).count(),0);
  assert.equal(await next.getByRole('link',{name:'查看用例任务'}).count(),1);
  assert.deepEqual(reads,['POST','GET']);
  assert.deepEqual(await page.evaluate(()=>window.pollTimers),[]);
});

test('仅真机账号打开全流程任务时，接口相关状态和跟进原因不会泄露',async t=>{
  const item=storyItem();
  item.commands={design_cases:{id:'d'.repeat(64),full_lifecycle:true,status:'joint_api_failed',
    lifecycle_status:'joint_api_failed',joint_api:{status:'api_failed'}}};
  const {page}=await open(t,{search:'?workbench_view=requirements',access:['ui.view'],
    versionResponses:[[storyVersion(item)]]});
  const pane=page.locator('.workbench-version-detail');
  await pane.locator('h4').waitFor();
  assert.doesNotMatch(await pane.innerText(),/接口|联测|API/);
  assert.equal(await pane.getByRole('button',{name:/证据待补|需跟进/}).count(),0);
});

test('仅真机账号直达原任务时不显示接口状态、错误原因、用例或报告链接',async t=>{
  const id='d'.repeat(64), api_execution_id='abcdef00-0000-4000-8000-000000000001';
  const pendingDesign={id,title:'核对原任务',status:'joint_api_failed',reason:'api_evidence_changed',
    joint_api:{status:'api_failed',api_evidence_verified:true},api_execution_id,api_cases:[{name:'内部用例',status:'FAILED'}]};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,pendingDesign,access:['ui.view','platform.configure']});
  const status=page.locator('.workbench-command-status').first();
  await status.filter({hasText:/核对原任务/}).waitFor();
  assert.doesNotMatch(await status.innerText(),/接口|api_/);
  const links=page.locator('.workbench-command-links').first();
  assert.doesNotMatch(await links.innerText(),/接口|内部用例|api_/);
  assert.equal(await links.locator('a[href*="executionId="]').count(),0);
});

test('签收必须有本版接口回执及有效检查，调试、试点、零断言和缺执行均不标绿',async t=>{
  const id='c'.repeat(64);
  const row={execution_case_id:jointRequest.execution_case_id,status:'PASSED',assertions_checked:2};
  const valid={api_job_id:jointRequest.id,status:'api_passed',api_execution_id:jointRequest.api_execution_id,
    api_cases:[row],api_evidence_verified:true};
  const payload={id,title:'联测验收',status:'qa_report_ready',qa_report:{accepted:true,planning_version_id:'102',
    scope:{status:'confirmed',api:'required'},platforms:[{platform:'ios',smoke:{status:'passed'},regression:{status:'passed'}}],joint_api:valid}};
  const {page}=await open(t,{width:375,search:'?workbench_view=home&requirement_command='+id,qaReport:payload});
  const panel=page.locator('.workbench-qa-verdict');
  assert.equal(await panel.getAttribute('data-accepted'),'true');
  let current;
  await page.route('**/requirement-design/command?id=*',route=>route.fulfill({json:{ok:true,...payload,qa_report:current}}));
  for(const joint_api of [undefined,{...valid,api_execution_type:'debug'},{...valid,reference_only:true},
      {...valid,pilot_only:true},{...valid,api_cases:[{...row,assertions_checked:0}]},
      {...valid,api_cases:[]},{status:'api_not_applicable',reason:'仅改布局'}]) {
    current={...payload.qa_report,joint_api};
    await page.reload();
    assert.equal(await panel.getAttribute('data-accepted'),'false');
    assert.doesNotMatch(await panel.innerText(),/验收通过|接口回归 · 通过/);
    assert.equal(await panel.locator('a[href*="executionId="]').count(),0);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  }
  current={...current,scope:{status:'confirmed',api:'not_applicable'}};
  await page.reload();
  assert.equal(await panel.getAttribute('data-accepted'),'true');
  assert.match(await panel.innerText(),/仅改布局/);
});

test('手机端从版本卡和测试全程直达原任务的接口场景，待补项不算已测',async t=>{
  const id='a'.repeat(64);
  const api_design={items:[{id:'s1',title:'领取成功',status:'mapped'},{id:'s2',title:'重复领取不扣次数',status:'unmapped'}],
    source_id:'b'.repeat(64),gaps:['还有一个场景需要核对。'],reason:'api_scenarios_mismatch'};
  const design={id,status:'completed',updated_at:1797292800};
  const item={...storyItem(),commands:{design_cases:design,run_tests:{id:'b'.repeat(64),status:'joint_api_blocked',
    joint_required:true,updated_at:1797300000,joint_api:{status:'api_coverage_blocked',reason:'api_scenarios_mismatch'}}}};
  const {page}=await open(t,{width:375,search:'?workbench_view=requirements',versionResponses:[[storyVersion(item)]],
    pendingDesign:{...design,title:item.title,api_design}});
  const pane=page.locator('.workbench-version-detail');
  const link=host=>host.getByRole('link',{name:'核对接口场景和缺口',exact:true});
  const href='?workbench_view=home&requirement_command='+id+'#api-design';
  assert.equal(await link(pane).getAttribute('href'),href);
  assert.match(await pane.locator('.workbench-version-next').innerText(),/核对需求材料与接口场景/);
  await pane.getByRole('button',{name:'查看测试全程'}).click();
  const trace=page.locator('.trace-detail');
  assert.equal(await link(trace).getAttribute('href'),href);
  await link(trace).click();
  const card=page.locator('[data-api-design]');
  assert.match(await card.innerText(),/已关联 1.*待关联 1/);
  assert.match(await card.innerText(),/未见本次正式执行证据/);
  assert.match(await card.innerText(),/重复领取不扣次数/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.waitForFunction(()=>document.activeElement?.hasAttribute('data-api-design'));
  assert.equal(await card.evaluate(el=>{
    const {top,width}=el.getBoundingClientRect();
    return top<innerHeight && document.elementFromPoint(el.getBoundingClientRect().left+width/2,top+8)?.closest('[data-api-design]')===el;
  }),true);
});

test('只读试点的场景关联不作正式执行展示，也不能从试点回执发起提单',async t=>{
  const id=jointRequest.id;
  const {page}=await open(t,{width:360,search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'completed',api_design:{pilot_only:true,items:[{id:'repeat',status:'mapped',title:'重复领取'}]},
      joint_api:{...storyJointFixture().commands.run_tests.joint_api,pilot_only:true}}});
  const card=page.locator('[data-api-design]');
  assert.match(await card.innerText(),/只读试点/);
  assert.match(await card.innerText(),/不能用于签收/);
  assert.equal(await page.getByRole('button',{name:'预览飞书缺陷'}).count(),0);
  assert.equal(await page.locator('[data-joint-api] a[href*="executionId="]').count(),0);
});

test('原任务分开呈现已关联与已测场景，未核对的执行不借用其他任务的证据',async t=>{
  const id=jointRequest.id;
  const api_design={items:[{id:'repeat',title:'重复领取',status:'mapped'},{id:'first',title:'首次领取',status:'mapped'}]};
  const joint_api=storyJointFixture().commands.run_tests.joint_api;
  const pendingDesign={id,status:'joint_api_failed',api_design,lifecycle_execution:{joint_api}};
  const {page}=await open(t,{width:375,search:'?workbench_view=home&requirement_command='+id,pendingDesign});
  const card=page.locator('[data-api-design]');
  assert.match(await card.innerText(),/已关联 2.*待关联 0/);
  assert.match(await card.innerText(),/有执行证据 2 \/ 2/);
  await page.route('**/requirement-design/command?id=*',route=>route.fulfill({json:{ok:true,...pendingDesign,
    lifecycle_execution:{joint_api:{...joint_api,api_job_id:'e'.repeat(64)}}}}));
  await page.reload();
  assert.match(await card.innerText(),/未见本次正式执行证据/);
  assert.equal(await page.locator('[data-joint-api] a[href*="executionId="]').count(),0);
  assert.equal(await page.getByRole('button',{name:'预览飞书缺陷'}).count(),0);
});

test('个人节点进度的填充比例只取已完成数，个人待办单独列在图例中',async t=>{
  const requirements=(...states)=>states.map((status,i)=>({...storyItem(),id:String(100+i),status}));
  const versions=[requirements('todo'),requirements('done','waiting','blocked'),requirements('done')].map((items,i)=>({
    ...storyVersion(items[0],String(i+10)),requirements:items}));
  const {page}=await open(t,{width:375,search:'?workbench_view=requirements',versionResponses:[versions]});
  const tiles=page.locator('.workbench-version-tile');
  await tiles.first().waitFor();
  for(const width of [375,1280]) {
    await page.setViewportSize({width,height:860});
    for(const [index,expected] of [0,1/3,1].entries()){
      const tile=tiles.filter({hasText:['0 / 1 完成','1 / 3 完成','1 / 1 完成'][index]});
      const ratio=await tile.locator('.workbench-version-bar').evaluate(bar=>
        [...bar.children].reduce((sum,s)=>sum+s.getBoundingClientRect().width,0)/bar.getBoundingClientRect().width);
      assert.ok(Math.abs(ratio-expected)<0.01,expected+' 实际填充 '+ratio);
      if(!expected)assert.match(await tile.locator('.workbench-version-legend').innerText(),/待我处理 1/);
    }
  }
});

test('每日回归空状态在浅色工作台上可读',async t=>{
  const {page}=await open(t,{width:375,search:'?workbench_view=home'});
  const empty=page.locator('.desk-runs > [role=status]').filter({hasText:'暂无可查看的真机定时任务'});
  await empty.waitFor();
  const contrast=await empty.evaluate(el=>{
    const rgb=getComputedStyle(el).color.match(/\d+/g).slice(0,3).map(value=>Number(value)/255)
      .map(n=>n<=0.04045?n/12.92:((n+0.055)/1.055)**2.4);
    return 1.05/(rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722+.05);
  });
  assert.ok(contrast>=4.5,'白底对比度 '+contrast);
});

test('材料重读的范围阻塞给出具体中文原因，保留原任务与用户填写的关注点', async t=>{
  const id='d'.repeat(64);
  const receipt={id,status:'completed',design_node:'completed',design:{source_id:'a'.repeat(64)},
    material_refresh:{status:'blocked',reason:'version_design_scope_changed',
      scope_reason:'design_owner_mismatch',focus:'保留本轮输入'}};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,pendingDesign:receipt,width:390});
  const area=page.locator('.workbench-command-links').first();
  await area.getByRole('button',{name:'重新读取 PRD/Figma 并生成草稿'}).waitFor();
  assert.match(await area.innerText(),/同步账号.*负责人/);
  assert.doesNotMatch(await area.innerText(),/version_design_scope_changed|design_owner_mismatch/);
  const reads=[];
  await page.route('**/requirement-design/command/**',route=>{
    reads.push(route.request().method());
    return route.fulfill({json:{ok:true,id,status:'checked',current_version:'53',expected_version:'52',
      version_issue:'planning_version_mismatch',design:{status:'completed',owner:'other'},
      review:{status:'not_configured'}}});
  });
  await area.getByRole('button',{name:'重新核对飞书状态'}).click();
  await area.getByText(/规划版本与原任务所选版本不一致/).waitFor();
  assert.match(await area.innerText(),/原任务.*52.*飞书.*53/);
  assert.match(await area.innerText(),/测试设计.*已完成.*同步账号/);
  assert.match(await area.innerText(),/无独立测试用例评审节点/);
  assert.equal(await area.locator('textarea').inputValue(),'保留本轮输入');
  const focusColor=await area.locator('label').first().evaluate(label=>getComputedStyle(label).color);
  assert.notEqual(focusColor,'rgb(208, 227, 220)');
  assert.deepEqual(reads,['GET']);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth > innerWidth),false);
  await page.setViewportSize({width:1280,height:900});
  const aligned=await area.evaluate(node=>{
    const midpoint=element=>{
      const range=document.createRange();
      range.selectNodeContents(element);
      const rect=range.getBoundingClientRect();
      return rect.y+rect.height/2;
    };
    return Math.abs(midpoint(node.querySelector('a')) - midpoint(node.querySelector('button'))) < 2;
  });
  assert.ok(aligned);
});

test('只读核对旧任务会核实原任务编号，失败后可以重试，查询不会触发重新生成',async t=>{
  const id='b'.repeat(64);
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'version_design_scope_changed'}});
  const area=page.locator('.workbench-command-links').first();
  const control=area.getByRole('button',{name:'重新核对飞书状态'});
  const reads=[];
  await page.route('**/requirement-design/command/**',route=>{
    const req=route.request(), url=new URL(req.url());
    reads.push([req.method(),url.pathname,url.search]);
    return route.fulfill({json:{ok:true,status:'checked',id:reads.length===1?'a'.repeat(64):id,
      expected_version:'52',current_version:'52',version_issue:null,
      design:{status:'completed',owner:'assigned'},review:{status:'active',owner:'unverified'}}});
  });
  await control.click();
  await area.getByText(/本次未能核对/).waitFor();
  assert.doesNotMatch(await area.innerText(),/设计.*已完成/);
  await control.click();
  await area.getByText(/测试评审.*进行中.*负责人待核实/).waitFor();
  assert.ok((await control.boundingBox()).height <= 48);
  assert.deepEqual(reads,Array(2).fill(['GET','/api/platform/requirement-design/command/feishu-status','?id='+id]));
  assert.match(await page.locator('.workbench-command-status').first().innerText(),/任务范围未核实/);
});

test('只读核对原任务期间切换任务，较晚返回的状态不能覆盖新任务',async t=>{
  const id='d'.repeat(64);
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'version_design_scope_changed'}});
  let answer;
  const pending=new Promise(resolve=>{answer=resolve;});
  await page.route('**/requirement-design/command/**',async route=>{
    await pending;
    return route.fulfill({json:{ok:true,status:'checked',id,expected_version:'52',current_version:'52',
      version_issue:null,design:{status:'completed',owner:'assigned'},review:{status:'not_configured'}}});
  });
  const control=page.getByRole('button',{name:'重新核对飞书状态'});
  const started=page.waitForRequest(/feishu-status/);
  await control.click();
  await started;
  assert.ok(await control.isDisabled());
  await page.route('**/requirement-design/command',route=>route.fulfill({json:{
    ok:true,title:'新的需求',preview:true,status:'prepare_cases'}}));
  await page.getByLabel('输入需求测试指令').fill('帮我生成新的需求');
  await page.getByRole('button',{name:'预览计划'}).click();
  await page.locator('.workbench-command-status').filter({hasText:'新的需求'}).waitFor();
  const finished=page.waitForResponse(/feishu-status/);
  answer();
  await (await finished).finished();
  assert.equal(await control.count(),0);
  assert.doesNotMatch(await page.locator('.workbench-command-form').first().innerText(),/设计.*已完成|无独立测试用例评审节点/);
});

test('材料重读与原草稿共用中文复核说明，保留问题位置并隐藏未知原因编号', async t=>{
  const id='d'.repeat(64);
  const gaps=[{code:'design_incomplete',subject:'人工检查第 2 项的操作步骤需要复核'},
    {code:'scope_uncovered',source:'P2',subject:'领取要求'},
    {code:'new_gap_code',subject:'新版本规则'}];
  const receipt={id,status:'completed',design_node:'completed',design:{source_id:'a'.repeat(64)},
    review_gaps:gaps,material_refresh:{status:'blocked',reason:'new_reason_code',review_node:'unverified',
      figma_unavailable:[{reason:'figma_frame_out_of_scope'},{reason:'unknown_figma_reason'}],review_gaps:gaps}};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,pendingDesign:receipt});
  const area=page.locator('.workbench-command-links').first();
  await area.getByRole('button',{name:'重新读取 PRD/Figma 并生成草稿'}).waitFor();
  const text=await area.innerText();
  assert.equal(text.split('当前设计资料不足 · 人工检查第 2 项的操作步骤需要复核').length,3);
  assert.equal(text.split('场景未覆盖 · P2 · 领取要求').length,3);
  assert.equal(text.split('待复核 · 新版本规则').length,3);
  assert.match(text,/未能确认测试评审节点/);
  assert.match(text,/画板未匹配到项目已配置的设计文件/);
  assert.doesNotMatch(text,/scope_uncovered|design_incomplete|new_gap_code|new_reason_code|unknown_figma_reason|figma_frame_out_of_scope|无独立测试用例评审节点/);
});

test('材料重读提交失败后，原面板仍能只读核对飞书状态', async t=>{
  const id='e'.repeat(64);
  const receipt={id,status:'completed',design_node:'completed',design:{source_id:'a'.repeat(64)}};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,pendingDesign:receipt});
  await page.route('**/requirement-design/command/refresh-materials',route=>
    route.fulfill({status:400,json:{ok:false,error:'模拟重读失败'}}));
  await page.route('**/requirement-design/command/feishu-status*',route=>
    route.fulfill({json:{ok:true,status:'unverified',id,reason:'design_story_unverified'}}));
  const area=page.locator('.workbench-command-links').first();
  await area.getByRole('button',{name:'重新读取 PRD/Figma 并生成草稿'}).click();
  await area.getByText(/模拟重读失败/).waitFor();
  await area.getByRole('button',{name:'重新核对飞书状态'}).click();
  await area.getByText(/无法核实飞书需求详情/).waitFor();
});

function recoveryCheck(id, versions=['52','53']) {
  return {ok:true, id, status:'checked', expected_version:'52', current_versions:versions,
    current_version:versions.length===1?'52':null, version_issue:versions.length===1?null:'planning_version_ambiguous',
    design:{status:'active',owner:'assigned'},review:{status:'waiting',owner:'assigned'},
    recovery:{available:true, planning_version_ids:versions, design_node_id:'design', prior_full_lifecycle:true}};
}
async function blockedDesignPage(t, width=1280) {
  const id='a'.repeat(64);
  const {page}=await open(t,{width,search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'version_design_scope_changed',title:'商品列表',full_lifecycle:true}});
  const area=page.locator('.workbench-command-links').first();
  const check=area.getByRole('button',{name:'重新核对飞书状态'});
  const resume=area.getByRole('button',{name:'只继续用例设计',exact:true});
  const confirm=area.getByRole('button',{name:'确认只继续用例设计',exact:true});
  await check.waitFor();
  assert.equal(await resume.count(),0);
  return {page,id,area,check,resume,confirm};
}

test('只读核对后续办原任务仅提交目标版本和经核实的全部关联，取消不会写入，手机端不溢出', async t=>{
  const {page,id,area,check,resume,confirm}=await blockedDesignPage(t,390);
  const writes=[];
  await page.route('**/requirement-design/command/**',route=>{
    const req=route.request();
    if(req.method()==='GET')return route.fulfill({json:recoveryCheck(id,['53','52'])});
    writes.push([req.method(),new URL(req.url()).pathname,req.postDataJSON()]);
    return route.fulfill({json:{ok:true,id,status:'queued',design_only_recovery:true}});
  });
  await check.click();
  await resume.waitFor();
  assert.match(await area.innerText(),/本次版本.*52/);
  assert.match(await area.innerText(),/其他关联版本.*53/);
  assert.doesNotMatch(await area.innerText(),/飞书 未核实/);
  await resume.click();
  assert.match(await area.innerText(),/取消原任务的自动评审和测试/);
  assert.match(await area.innerText(),/不修改其他版本/);
  assert.match(await area.innerText(),/不.*评审.*不.*测试/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await area.getByRole('button',{name:'取消',exact:true}).click();
  assert.equal(await confirm.count(),0);
  assert.deepEqual(writes,[]);
  await resume.click();
  await confirm.evaluate(button=>{button.click();button.click();});
  await area.getByText(/已按原任务排队/).waitFor();
  assert.equal(await confirm.count(),0);
  assert.deepEqual(writes,[['POST','/api/platform/requirement-design/command/resume-design-only',
    {id,version:'52',versions:['53','52'],node:'design'}]]);
});

test('只读核对的续办入口拒绝未确认、错版本、重复或不一致的版本集以及非本人设计',async t=>{
  const {page,id,area,check,resume}=await blockedDesignPage(t);
  const yes=recoveryCheck(id);
  const writes=[];
  let reply;
  await page.route('**/requirement-design/command/**',route=>{
    if(route.request().method()!=='GET')writes.push(route.request().method());
    return route.fulfill({json:reply});
  });
  for(const diff of [{available:false},{available:1},{design_node_id:' '},{planning_version_ids:['53']},
    {planning_version_ids:['52','52']},{planning_version_ids:['52','54']},{prior_full_lifecycle:null},
    {design:{status:'active',owner:'other'}},{design:{status:'completed',owner:'assigned'}},
    {version_issue:'planning_version_mismatch'}, {current_versions:['53','53']}]) {
    reply=['design','version_issue','current_versions'].some(k=>k in diff)?{...yes,...diff}:
      {...yes,recovery:{...yes.recovery,...diff}};
    await check.click();
    await area.getByText(/飞书当前状态/).waitFor();
    assert.equal(await resume.count(),0,JSON.stringify(diff));
  }
  assert.deepEqual(writes,[]);
});

test('只读核对后续办只发一次，回执不符时必须重新核对，单版本不显示旧全流程提示',async t=>{
  const {page,id,area,check,resume,confirm}=await blockedDesignPage(t);
  const info=recoveryCheck(id,['52']);
  info.recovery.prior_full_lifecycle=false;
  const writes=[];
  await page.route('**/requirement-design/command/**',route=>{
    const req=route.request();
    if(req.method()==='GET')return route.fulfill({json:info});
    writes.push(req.postDataJSON());
    return route.fulfill({json:{ok:true,id:'c'.repeat(64),status:'queued',design_only_recovery:true}});
  });
  await check.click();
  await resume.click();
  assert.doesNotMatch(await area.innerText(),/取消原任务的自动评审和测试|其他关联版本/);
  await confirm.click();
  await area.getByText(/未能确认提交结果/).waitFor();
  assert.equal(await resume.count(),0);
  assert.equal(await confirm.count(),0);
  assert.doesNotMatch(await area.innerText(),/已按原任务排队/);
  await check.click();
  await resume.waitFor();
  assert.deepEqual(writes,[{id,version:'52',versions:['52'],node:'design'}]);
});

test('材料读取区分未登记、链接格式、域名不匹配和域名未配置', async t=>{
  const id='c'.repeat(64);
  const materials=['out_of_scope','scope_link_invalid','scope_host_mismatch','scope_host_unconfigured'].map(
    code=>({source:'prd',status:'blocked',reason:'prd_document_'+code}));
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'awaiting_materials',materials}});
  const items=page.locator('.workbench-command-links li');
  await items.first().waitFor();
  const labels=await items.allInnerTexts();
  assert.equal(labels.length,4);
  assert.match(labels[0],/尚未登记/);
  assert.match(labels[1],/链接格式/);
  assert.match(labels[2],/域名.*不一致/);
  assert.match(labels[3],/域名.*未配置或无效/);
  assert.doesNotMatch(labels.slice(1).join(' '),/尚未登记|prd_document/);
});

test('只继续设计的任务不提供同步并完成评审入口',async t=>{
  const id='b'.repeat(64);
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'prd_only_design_ready',prd_sync_confirmation_revision:'f'.repeat(64),
      design_only_recovery:true}});
  await page.getByRole('button',{name:'确认无设计稿并同步'}).waitFor();
  assert.equal(await page.getByRole('button',{name:'同步并核对飞书用例评审'}).count(),0);
});

test('只继续设计的版本卡保留原任务链接，不提供提交全流程按钮',async t=>{
  const item=storyItem(), id='c'.repeat(64);
  item.commands={design_cases:{id,status:'queued',design_only_recovery:true}};
  const {page}=await open(t,{search:'?workbench_view=requirements',versionResponses:[[storyVersion(item)]]});
  const next=page.getByRole('region',{name:'下一步'});
  const linked=next.getByRole('link',{name:'查看用例任务'});
  await linked.waitFor();
  assert.match(await linked.getAttribute('href'),new RegExp('requirement_command='+id));
  assert.equal(await next.getByRole('button',{name:'提交需求全流程'}).count(),0);
  assert.match(await next.innerText(),/只继续用例设计/);
});

test('只读核对后续办结果晚于新任务返回，旧状态不能覆盖新任务',async t=>{
  const {page,id,check,resume,confirm}=await blockedDesignPage(t);
  let release;
  const hold=new Promise(resolve=>{release=resolve;});
  await page.route('**/requirement-design/command/feishu-status*',route=>route.fulfill({json:recoveryCheck(id)}));
  await page.route('**/requirement-design/command/resume-design-only',async route=>{
    await hold;
    return route.fulfill({json:{ok:true,id,status:'queued',design_only_recovery:true}});
  });
  await page.route('**/requirement-design/command',route=>route.fulfill({json:{
    ok:true,title:'新的需求',preview:true,status:'prepare_cases'}}));
  await check.click();
  await resume.click();
  const started=page.waitForRequest(/resume-design-only/);
  await confirm.click();
  await started;
  assert.ok(await check.isDisabled());
  await page.getByLabel('输入需求测试指令').fill('帮我生成新的需求');
  await page.getByRole('button',{name:'预览计划'}).click();
  const status=page.locator('.workbench-command-status').first();
  await status.filter({hasText:'新的需求'}).waitFor();
  const finished=page.waitForResponse(/resume-design-only/);
  release();
  await (await finished).finished();
  assert.match(await status.innerText(),/新的需求/);
  assert.doesNotMatch(await page.locator('.workbench-command-form').first().innerText(),/已按原任务排队/);
});

test('工作台先列出同名候选，选定版本后才提交，真实进度与低覆盖确认分开显示', async t => {
  const {page} = await open(t,{width:390});
  const posts = [];
  const id = 'a'.repeat(64), revision = 'b'.repeat(64);
  const binding={design_story_id:'456',selection:{version_case_design:true,planning_version_id:'51'}};
  const draft = {...binding,ok:true,id, title:'EP one 设置',status:'prd_design_coverage_pending',case_count:10,
    design_gap_revision:revision,uncovered_labels:{R2:'旧入口已移除'},
    design_sync_coverage:{covered:1,total:2,met:false,eligible:false,threshold:95,missing:['R2'],origin:'platform'}};
  let running = true;
  await page.route('**/requirement-design/command**', async route => {
    if (route.request().method()==='GET') return route.fulfill({json:running?
      {...binding,ok:true,id,status:'queued',design_progress:{stage:'repairing',calls:3,elapsed:77}}:draft});
    const body = route.request().postDataJSON();
    posts.push(body);
    if (body.lookup_design) return route.fulfill({json:{ok:true,status:'design_matches',matches:
      ['123','456','789'].map((story,i)=>({story,link:'https://project.feishu.cn/test/story/detail/'+story,
        ...(i===2?{read_only_reason:'design_owner_mismatch'}:{}),
        title:'EP one 设置',active:true,version:String(i+50),version_label:'V2.'+i}))}});
    if (body.accept_uncovered) return route.fulfill({json:{ok:true,id,status:'prd_only_sync_queued',design_gap_approval:{revision}}});
    return route.fulfill({json:{ok:true,id,status:'queued'}});
  });
  await page.getByRole('textbox',{name:'输入需求测试指令'}).fill('帮我生成这条需求的测试用例：EP one 设置');
  await page.getByRole('button',{name:'查找需求并生成用例'}).click();
  const choices = page.getByRole('button',{name:'选择此需求'});
  await page.getByText(/仅查看 · 当前同步账号/).waitFor();
  assert.equal(await choices.count(),2);
  await choices.nth(1).click();
  await page.getByRole('button',{name:'返回选择'}).click();
  assert.deepEqual(posts,[{command:'EP one 设置',lookup_design:true}]);
  await choices.nth(1).click();
  await page.getByRole('dialog').getByRole('button',{name:'生成并同步用例'}).click();
  const status=page.locator('.workbench-command-status');
  await status.filter({hasText:'正在补写遗漏场景'}).waitFor();
  assert.match(await status.innerText(),/1 分 17 秒.*3 次/);
  assert.deepEqual(posts[1],{command:'https://project.feishu.cn/test/story/detail/456',version_case_design:'51'});
  running=false;
  const button=page.getByRole('button',{name:/同步到 AgileTC 和飞书/});
  await button.waitFor({timeout:7000});
  await page.getByText('查看 1 项未覆盖规则').click();
  assert.match(await page.getByRole('region',{name:'手动同步用例'}).innerText(),/旧入口已移除/);
  assert.equal(posts.length,2);
  await button.click();
  await page.getByText(/已确认保留未覆盖项/).waitFor();
  assert.deepEqual(posts[2],{id,revision,accept_uncovered:true});
});

test('候选按飞书项目、需求编号和版本显示已读取的中文名称与原任务',async t=>{
  const link='https://project.feishu.cn/example/story/detail/208';
  const item={id:'208',title:'设备异常',status:'todo',link,steps:[{phase:'design',status:'todo',mine:true}],
    commands:{design_cases:{id:'e'.repeat(64),selection:{version_case_design:true,planning_version_id:'23'},status:'prd_design_coverage_pending'}}};
  const {page}=await open(t,{width:390,versionResponses:[[
    {id:'23',project:'example',title:'智小白3D-V2.0.6',updated_at:1796151200000,requirements:[item]}
  ]]});
  await page.route('**/requirement-design/command',r=>r.fulfill({json:{ok:true,status:'design_matches',
    matches:['23','25'].map(version=>({version,link,story:'208',title:'设备异常',active:true}))}}));
  const input=page.getByRole('textbox',{name:'输入需求测试指令'});
  await input.fill('设备异常');
  await page.getByRole('button',{name:'查找需求并生成用例'}).click();
  const choices=page.locator('[data-design-choices]');
  await choices.getByText('智小白3D-V2.0.6 · #23',{exact:true}).waitFor();
  assert.equal(await choices.getByRole('link',{name:'查看原任务'}).count(),1);
  assert.equal(await choices.getByText('版本 #25',{exact:true}).count(),1);
  await input.fill('另外的需求');
  assert.equal(await choices.count(),0);
});

test('核对用例分列业务依据、草稿与数量冲突，不能手动放行',async t=>{
  const draft={id:'5'.repeat(64),title:'历史记录',status:'prd_design_coverage_pending',
    design:{design_id:'1'.repeat(32),source_id:'6'.repeat(64)},review_gaps:[
      {code:'confirmed_rule_conflict',subject:'首行包含在 10 行内',sentence:'<b>首行</b>另列十条',
        verdict:'conflict',reason:'1 + 10 = 11',location:'cases[0]'},
      {code:'confirmed_rule_conflict',subject:'灯语',verdict:'insufficient',reason:'缺少断言'},
      {code:'confirmed_rule_conflict',subject:'网络恰好为 -60',verdict:'pending',reason:'尚未确定'}],
      design_sync_coverage:{met:false,total:45,covered:41,threshold:95,eligible:false,origin:'platform',missing:['P1','P2','P3','P4']},design_gap_revision:'a'.repeat(64)};
  const {page}=await open(t,{width:390,pendingDesign:draft,search:'?workbench_view=home&requirement_command='+draft.id});
  const pane=page.getByRole('region',{name:'用例核对'});
  await pane.waitFor({timeout:1800});
  const content=await pane.innerText();
  for (const label of ['首行包含在 10 行内','<b>首行</b>另列十条','1 + 10 = 11','依据不足','用例 1']) assert.ok(content.includes(label),label);
  assert.equal(await pane.locator('b').count(),0);
  assert.equal(await page.getByText(/你可以核对并接受剩余缺口/).count(),0);
  await pane.getByText('需要确认',{exact:true}).waitFor();
  assert.equal(await pane.locator('.wi-red').count(),2);
  assert.equal(await pane.locator('.wi-amber').count(),2);
  assert.equal(await page.getByRole('button',{name:/同步到 AgileTC 和飞书/}).count(),0);
  assert.equal(await page.getByRole('button',{name:/接受缺口并同步/}).count(),0);
  assert.ok(await pane.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
});

test('区分本版口径和历史建议，危险链接不可点且冲突展开',async t=>{
  const draft={id:'3'.repeat(64),status:'prd_design_coverage_pending',title:'更多设置',
    design_experience:{confirmed:[{source:'P3',text:'故障灯红色常亮'}],
      conflicts:[{source:'P3',text:'红色常亮',historical_source:'P1',historical_text:'红色慢闪'}],
      suggestions:[{title:'历史灯语',summary:'旧固件',source_url:'javascript:alert(1)',version_id:'15',story_id:'101'}]}};
  const {page}=await open(t,{width:390,pendingDesign:draft,search:'?workbench_view=home&requirement_command='+draft.id});
  const pane=page.getByRole('region',{name:'测试经验'});
  await pane.waitFor({timeout:1300});
  assert.match(await pane.innerText(),/P3.*故障灯红色常亮/s);
  assert.match(await pane.innerText(),/红色慢闪/);
  await pane.getByText(/历史建议.*不计入覆盖/).click();
  assert.match(await pane.innerText(),/旧固件/);
  assert.equal(await pane.locator('a').count(),0);
});

test('独立审核区分已采纳修订、倒退和未完成',async t=>{
  const draft={id:'b'.repeat(64),status:'prd_design_coverage_pending',title:'设置',
    design_repairs:[{accepted:false,completed:false},{accepted:false,completed:true,resolved:2,introduced:1},
      {accepted:true,completed:true,resolved:3,introduced:0}]};
  const {page}=await open(t,{width:390,pendingDesign:draft,search:'?workbench_view=home&requirement_command='+draft.id});
  const pane=page.getByRole('region',{name:'补漏记录'});
  await pane.waitFor({timeout:1400});
  const output=await pane.innerText();
  for(const msg of ['审核未完成','新增 1 项','保留原稿','已采纳','解决 3 项']) assert.ok(output.includes(msg),msg);
});

test('任务中心只读查看并从服务端恢复设计阶段',async t=>{
  const draft={id:'c'.repeat(64),status:'prd_design_coverage_pending',title:'绑定引导',
    design_events:[{stage:'reading',updated:1781010000,seq:1,attempt:1,calls:0},{stage:'checking',updated:1781010010,seq:2,attempt:1,calls:5}]};
  const {page}=await open(t,{width:1280,pendingDesign:draft});
  await page.route('**/requirement-design/design-tasks',route=>route.fulfill({json:{ok:true,items:[draft]}}));
  await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:'执行记录',exact:true}).click();
  const link=page.getByRole('link',{name:/绑定引导/});
  await link.waitFor({timeout:1400});
  const center=page.getByRole('region',{name:'用例任务中心'});
  const summary=center.getByRole('status');
  assert.match(await summary.innerText(),/个人用例任务 1 条/);
  await center.getByRole('button',{name:'已完成 0'}).click();
  assert.match(await summary.innerText(),/已完成 0 条.*共 1 条/);
  await center.getByRole('button',{name:'全部 1'}).click();
  assert.match(await link.getAttribute('href'),new RegExp('requirement_command='+draft.id+'$'));
  await link.click();
  const events=page.getByRole('region',{name:'任务进度'});
  await events.waitFor({timeout:2200});
  assert.equal(await events.locator('li').count(),2);
  assert.match(await events.innerText(),/读取飞书需求.*检查覆盖情况/s);
  await page.reload();
  await events.waitFor({timeout:2200});
  assert.equal(await events.locator('li').count(),2);
});

test('同步中断只读核对原版本并按需查规则依据',async t=>{
  const draft={id:'b'.repeat(64),title:'授权复验',status:'design_node_pending',
    design:{design_id:'a'.repeat(32),source_id:'a'.repeat(64)}};
  const {page}=await open(t,{width:390,pendingDesign:draft,search:'?workbench_view=home&requirement_command='+draft.id});
  const writes=[];
  page.on('request',r=>{if(r.method()==='POST') writes.push(r.url());});
  await page.route('**/audit-index?*',r=>r.fulfill({json:{ok:true,id:draft.id,run:draft.design.design_id,
    items:[{rule:'P1-1',source:'P1',cases:['caseA'],locations:['P1.2'],objections:['disputed']}]}}));
  await page.getByText(/先核对飞书回执/).waitFor({timeout:1200});
  await page.getByRole('button',{name:'查看逐条审核依据'}).click();
  await page.getByText(/P1-1.*P1.2.*caseA.*异议/).waitFor({timeout:1000});
  assert.equal(await page.getByRole('button',{name:'重新核对飞书状态'}).count(),1);
  assert.deepEqual(writes,[]);
});

test('场景联测按同一报告展示，接口异常与端上通过并列', async t=>{
  const id='c'.repeat(64),api='abc12345-0000-1111-2222-0123456789ab',batch='uib_'+'1'.repeat(32);
  const report={planning_version_id:'8',accepted:false,platforms:[{platform:'android',regression:{
    id:batch,status:'passed',archived:true,report_revision:'a'.repeat(64)}}],
    joint_api:{status:'api_failed',api_execution_id:api,api_evidence_verified:true,
      api_cases:[{name:'晒单',status:'FAILED',execution_case_id:'case_1',assertions_checked:1}]},
    scenario_matrix:{rows:[{title:'晒单奖励',status:'failed',reason:'同单奖励重复',
      android:{status:'passed',batch_id:batch,attempt_id:'try_1'},ios:{status:'not_run'},
      api:{status:'failed',execution_id:api,execution_case_id:'case_1'}}]}};
  const {page}=await open(t,{width:390,search:'?workbench_view=home&requirement_command='+id,qaReport:{
    id,title:'种草激励',status:'qa_report_incomplete',qa_report:report}});
  const grid=page.getByRole('region',{name:'场景联测'});
  await grid.waitFor({timeout:1500});
  assert.match(await grid.innerText(),/晒单奖励.*通过.*未执行.*失败.*同单奖励重复/s);
  assert.match(await grid.locator('a').first().getAttribute('href'),/report_revision=a+&ui_attempt=try_1/);
  assert.match(await grid.locator('a').last().getAttribute('href'),/executionCaseId=case_1/);
  assert.ok(await grid.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
});

test('confirmed PRD live progress replaces waiting copy and follows model stages', async t => {
  const pendingDesign = {id:'6'.repeat(64), title:'调试入口', status:'awaiting_design_confirmation',
    confirmation_revision:'7'.repeat(64), prd_only_revision:'7'.repeat(64),
    design_progress:{stage:'generating', elapsed:510, calls:14, idle:1}};
  const {page}=await open(t, {pendingDesign, search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  await page.getByText(/正在生成用例.*14 次模型请求/).waitFor({timeout:5000});
  assert.equal(await page.getByText(/正在等待工作台处理/).count(),0);
  pendingDesign.design_progress={stage:'checking', elapsed:728, calls:22, idle:10};
  await page.getByText(/正在检查覆盖情况.*22 次模型请求/).waitFor({timeout:8500});
  assert.equal(await page.getByRole('button',{name:'先按需求文档生成'}).count(),0);
});

for(const width of [1520,390]) test('progress scroll stays at the selected row across updates '+width,async t=>{
  const pendingDesign={id:'8'.repeat(64),title:'任务',status:'awaiting_design_confirmation',
    confirmation_revision:'9'.repeat(64),prd_only_revision:'9'.repeat(64),
    design_progress:{stage:'repairing',elapsed:840,calls:24,idle:5},
    design_events:Array.from({length:17},(_,i)=>({seq:i+1,attempt:2,stage:'generating',updated:1796191200+i,calls:i+1}))};
  const {page}=await open(t,{width,pendingDesign,search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  const list=page.locator('[data-timeline] .wi-events');
  await list.waitFor();
  const y=await list.evaluate(e=>{e.scrollTop=158;window.listBefore=e;return e.scrollTop;});
  assert.ok(y>0);
  pendingDesign.design_events.push({seq:18,attempt:2,stage:'checking',updated:1796191309,calls:25});
  await list.getByText(/本轮请求 25 次/).waitFor({timeout:9000});
  assert.equal(await list.evaluate(e=>e.scrollTop),y);
  assert.equal(await list.evaluate(e=>window.listBefore===e),true);
  await page.getByRole('button',{name:'查看最新进度'}).click();
  assert.ok(await list.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop<2));
  await list.evaluate(e=>e.scrollTop=100);
  pendingDesign.status='completed';
  delete pendingDesign.design_progress;
  pendingDesign.design_events.push({seq:19,attempt:2,stage:'completed',updated:1796191409,calls:26});
  await list.getByText(/本轮请求 26 次/).waitFor({timeout:9000});
  assert.equal(await list.evaluate(e=>e.scrollTop),100);
});

for (const status of ['design_busy','design_failed']) test('sync eligibility explains '+status+' without offering an unsafe write',async t=>{
  const pendingDesign={id:'c'.repeat(64),title:'调试入口',status,
    design_events:[{seq:1,stage:status,attempt:2,updated:1796191200,calls:0}],
    ...(status==='design_failed'?{reason:'prd_audit_incomplete',design:{design_id:'d'.repeat(32)}}:{})};
  const {page}=await open(t,{width:390,pendingDesign,search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  const card=page.locator('.wi-live');
  await card.waitFor({timeout:2200});
  assert.match(await card.innerText(),status==='design_busy'?/等待生成资源/:/审核未完成.*手动同步/s);
  assert.equal(await page.getByRole('button',{name:/同步到 AgileTC 和飞书|接受缺口并同步设计/}).count(),0);
  assert.equal(await page.getByRole('button',{name:'查看逐条审核依据'}).count(),status==='design_failed'?1:0);
  assert.ok(await card.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
});

for (const width of [390,1500]) test('incomplete audit shows an explicit one-click design-only action '+width,async t=>{
  const id='8'.repeat(64),revision='7'.repeat(64);
  const pendingDesign={id,title:'测试助手增加epone调试',status:'prd_design_coverage_pending',design_gap_revision:revision,
    case_count:54,design:{design_id:'a'.repeat(32),status:'design_failed',reason:'prd_audit_incomplete'},
    manual_audit:{rules:136,pending:70,disputed:16}};
  const {page}=await open(t,{width,pendingDesign,search:'?workbench_view=home&requirement_command='+id});
  const posts=[];
  await page.route('**/requirement-design/command/confirm-design-gaps',route=>{
    posts.push(route.request().postDataJSON());
    return route.fulfill({json:{ok:true,id,status:'prd_only_sync_queued',design_gap_approval:{revision,manual_audit:pendingDesign.manual_audit}}});
  });
  const panel=page.getByRole('region',{name:'手动同步用例'});
  await panel.waitFor({timeout:3000});
  assert.match(await panel.innerText(),/54 条用例.*暂无正式覆盖率.*70 处原文.*16 条用例.*完成飞书设计.*不推进评审/s);
  assert.ok(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1));
  assert.equal(posts.length,0);
  const action=panel.getByRole('button',{name:'同步到 AgileTC 和飞书'});
  await action.evaluate(el=>{el.click();el.click()});
  await page.getByText(/已人工接受未核实项/).waitFor({timeout:2500});
  assert.deepEqual(posts,[{id,revision,accept_uncovered:true}]);
});

test('direct design task loads the release summary independently and only once', async t => {
  const id='b'.repeat(64);
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,title:'测试助手',status:'design_running'}});
  await page.locator('.desk-summary [aria-label="选择要查看的版本"]').waitFor();
  await page.locator('.wb-queue').getByText('线盒色号筛选',{exact:true}).first().waitFor();
  assert.equal(await page.getByText('正在读取我的需求…').count(),0);
  assert.equal(await page.evaluate(()=>performance.getEntriesByType('resource').filter(x=>x.name.endsWith('/my-versions')).length),1);
});

test('a submitted draft can continue Feishu delivery without another generation', async t => {
  const id='a'.repeat(64), revision='b'.repeat(64);
  const pendingDesign={id,status:'draft_writeback_conflict',title:'测试助手',design_gap_approval:{revision:'c'.repeat(64)},
    resume_design_delivery:revision};
  const {page}=await open(t,{width:390,pendingDesign,search:'?workbench_view=home&requirement_command='+id});
  const posts=[];
  await page.route('**/requirement-design/command/confirm-design-gaps',route=>{
    posts.push(route.request().postDataJSON());
    return route.fulfill({json:{ok:true,id,status:'prd_only_sync_queued',design_gap_approval:pendingDesign.design_gap_approval}});
  });
  await page.getByRole('button',{name:'核对原用例并继续回填飞书'}).click();
  await page.getByText(/已确认缺口，等待同步用例设计/).waitFor();
  assert.deepEqual(posts,[{id,revision,accept_uncovered:true}]);
  const refreshed=page.waitForResponse(/\/my-versions$/);
  Object.assign(pendingDesign,{status:'completed',design_node:'completed',
    agiletc_url:'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'});
  await refreshed;
  await page.getByRole('link',{name:'查看 AgileTC 用例'}).waitFor();
  assert.equal(posts.length,1);
});

test('overview read failure can be retried on a deep link without resubmitting the task', async t => {
  const id='c'.repeat(64);
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+id,
    pendingDesign:{id,status:'design_running',title:'测试助手'}});
  let reads=0;
  await page.route('**/my-versions',route=>++reads===1?route.abort():route.fulfill({json:{status:'ready',versions:[]}}));
  await page.reload();
  await page.getByRole('button',{name:'重试加载需求'}).click();
  await page.locator('.desk-summary').getByText('暂无可汇总的个人需求。').waitFor();
  assert.equal(reads,2);
});

test('手机续办区分未回读与真实冲突，核对空栏不重复生成或同步', async t=>{
  const id='a'.repeat(64);
  const pendingDesign={id,status:'draft_writeback_conflict',reason:'case_link_unverified',title:'设计续办',
    selection:{version_case_design:true,planning_version_id:'52'},delivery_checkpoint:{phase:'submitted',case_id:51},
    design_gap_approval:{revision:'c'.repeat(64)},resume_design_delivery:'e'.repeat(64)};
  const {page}=await open(t,{width:390,pendingDesign,search:'?workbench_view=home&requirement_command='+id});
  const posts=[];
  page.on('request',req=>{ if(req.method()==='POST') posts.push(req.url()); });
  await page.route('**/requirement-design/command/feishu-status*',route=>route.fulfill({json:{
    id,status:'checked',expected_version:'52',current_version:'52',version_issue:null,link_state:'empty',
    design:{status:'active',owner:'assigned'},review:{status:'not_configured'},smoke:{status:'not_configured'},
    qa:{status:'waiting'},story:'123',story_link:'https://project.feishu.cn/team/story/detail/123'}}));
  await page.getByText(/没有读到可核实的用例链接栏/).first().waitFor();
  const panel=page.getByRole('region',{name:'同步进度'});
  await panel.getByText(/AgileTC 用例集 51/).waitFor();
  await page.getByRole('button',{name:'重新核对飞书状态'}).click();
  await page.getByText(/链接栏为空/).waitFor();
  await page.getByText('测试冒烟 · 无独立节点').waitFor();
  await page.getByText(/飞书设计链接待补充/).waitFor();
  assert.equal(await page.getByText(/没有读到可核实的用例链接栏/).count(),0);
  assert.equal(await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1),false);
  assert.equal(await page.getByText(/飞书字段已有内容|case_link_unverified/).count(),0);
  assert.deepEqual(posts,[]);
});

test('仅设计交付后只读定位到同版 QA 待办，不启动评审或联测',async t=>{
  const id='a'.repeat(64), approval='b'.repeat(64);
  const pendingDesign={id,status:'completed',design_node:'completed',case_count:5,manual_design_delivery:approval,
    design_gap_approval:{revision:approval},selection:{version_case_design:true,planning_version_id:'52'},
    design:{status:'design_completed'},agiletc_url:'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'};
  const {page}=await open(t,{pendingDesign,search:'?workbench_view=home&requirement_command='+id});
  await page.route('**/requirement-design/command/feishu-status*',route=>route.fulfill({json:{
    id,status:'checked',expected_version:'52',current_version:'52',version_issue:null,design:{status:'completed',owner:'assigned'},
    review:{status:'not_configured'},smoke:{status:'not_configured'},qa:{status:'active',owner:'assigned'},
    story:'123',story_link:'https://project.feishu.cn/team/story/detail/123'}}));
  await page.getByText(/未自动评审或启动测试/).waitFor();
  await page.getByRole('button',{name:'重新核对飞书状态'}).click();
  assert.equal(await page.getByRole('link',{name:'查看本版QA 验证待办'}).getAttribute('href'),
    '?workbench_view=home#qa-story=team/123/52');
});

test('任务中心断网保留只读旧内容，恢复可打开，权限变化后立即清空',async t=>{
  const {page}=await open(t,{width:390});
  const item={id:'c'.repeat(64),title:'设计卡片',status:'draft_writeback_conflict',reason:'case_link_different'};
  let state='ok';
  await page.route('**/requirement-design/design-tasks',route=>state==='offline'?route.abort():
    state==='forbidden'?route.fulfill({status:403,json:{error:'forbidden'}}):route.fulfill({json:{ok:true,items:[item]}}));
  await page.getByRole('button',{name:'全部导航'}).click();
  await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:'执行记录',exact:true}).click();
  const center=page.getByRole('region',{name:'用例任务中心'});
  const reload=center.getByRole('button',{name:'刷新进度'});
  await center.getByRole('link',{name:/已有其他链接/}).waitFor();
  state='offline';
  await reload.click();
  await center.getByText(/连接中断/).waitFor();
  await center.getByText('设计卡片').waitFor();
  assert.equal(await center.locator('a[href]').count(),0);
  state='ok';
  await reload.click();
  await center.getByRole('link',{name:/已有其他链接/}).waitFor();
  state='forbidden';
  await reload.click();
  await center.getByText(/未能读取任务/).waitFor();
  assert.equal(await center.getByText('设计卡片').count(),0);
});

test('没有评审节点只提供设计同步，已提交全流程的按钮明确说明范围',async t=>{
  const draft={id:'c'.repeat(64),title:'用例设计',status:'prd_only_design_ready',review_option:'not_configured',
    prd_sync_confirmation_revision:'7'.repeat(64)};
  const {page}=await open(t,{search:'?workbench_view=home&requirement_command='+draft.id,pendingDesign:draft});
  await page.getByText(/飞书流程没有独立评审节点/).waitFor();
  await page.getByRole('button',{name:'确认无设计稿并同步'}).waitFor();
  assert.equal(await page.getByRole('button',{name:'同步并核对飞书用例评审'}).count(),0);
  Object.assign(draft,{review_option:'waiting',full_lifecycle:true});
  await page.reload();
  await page.getByRole('button',{name:'同步并继续全流程'}).waitFor();
  assert.equal(await page.getByRole('button',{name:'确认无设计稿并同步'}).count(),0);
});

test('飞书直接进入 QA 验证时，下一步能准备报告且不代为提交',async t=>{
  const item=storyItem();
  item.steps=[{...item.steps[0],status:'done'},{phase:'qa',label:'QA测试环境验证',mine:true,status:'todo'}];
  const {page}=await open(t,{search:'?workbench_view=requirements',versionResponses:[[storyVersion(item)]]});
  const posts=[];
  page.on('request',req=>{if(req.method()==='POST') posts.push(req.url());});
  await page.getByRole('region',{name:'下一步'}).getByRole('button',{name:'填写报告指令'}).click();
  assert.equal(
    await page.locator('input,textarea').evaluateAll((inputs,value)=>inputs.filter(el=>el.value===value).length,'生成 QA 报告 '+item.link),1);
  assert.deepEqual(posts,[]);
});

function deliverySample() {
  return {id:'d'.repeat(64),status:'draft_writeback_conflict',title:'同步回执',
    selection:{version_case_design:true,planning_version_id:'52'},delivery_checkpoint:{phase:'submitted',case_id:51},
    design_gap_approval:{revision:'c'.repeat(64)},resume_design_delivery:'e'.repeat(64)};
}

function completedDelivery(receipt) {
  return {id:receipt.id,status:'completed',title:receipt.title,design_node:'completed',
    agiletc_url:'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'};
}

test('原任务重新获得焦点时只读确认另一页已完成的同步，不触发第二次提交',async t=>{
  const pendingDesign=deliverySample();
  const {page}=await open(t,{pendingDesign,search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  const action=page.getByRole('button',{name:'核对原用例并继续回填飞书'});
  await action.waitFor();
  const log=[];
  await page.route('**/requirement-design/command**',route=>{
    log.push(route.request().method());
    return route.fulfill({json:{ok:true,...completedDelivery(pendingDesign)}});
  });
  await page.evaluate(()=>{window.dispatchEvent(new Event('focus'));window.dispatchEvent(new Event('focus'));});
  await page.getByRole('link',{name:'查看 AgileTC 用例'}).waitFor();
  assert.equal(await action.count(),0);
  assert.deepEqual(log,['GET']);
});

test('同步提交回包丢失后自动查询原回执，只提交一次',async t=>{
  const pendingDesign=deliverySample();
  const {page}=await open(t,{pendingDesign,search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  const action=page.getByRole('button',{name:'核对原用例并继续回填飞书'});
  await action.waitFor();
  const log=[];
  await page.route('**/requirement-design/command**',route=>{
    const method=route.request().method();
    log.push(method);
    return method==='POST'?route.abort():route.fulfill({json:{ok:true,...completedDelivery(pendingDesign)}});
  });
  await action.click();
  await page.getByRole('link',{name:'查看 AgileTC 用例'}).waitFor();
  assert.deepEqual(log,['POST','GET']);
});

test('续办断线期间冻结旧按钮，联网后恢复，失去权限清空详情',async t=>{
  const pendingDesign=deliverySample();
  const {page}=await open(t,{width:390,pendingDesign,search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  const action=page.getByRole('button',{name:'核对原用例并继续回填飞书'});
  await action.waitFor();
  const log=[];
  let state='offline';
  await page.route('**/requirement-design/command**',route=>{
    log.push(route.request().method());
    if(state==='offline')return route.abort();
    if(state==='forbidden')return route.fulfill({status:403,json:{error:'forbidden'}});
    return route.fulfill({json:{ok:true,...pendingDesign}});
  });
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await page.getByText(/暂时无法核对原任务/).waitFor();
  assert.equal(await action.isEnabled(),false);
  state='ok';
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await page.waitForFunction(()=>document.querySelector('.wi-delivery button:enabled'));
  state='forbidden';
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await page.getByText(/原任务已不可访问/).waitFor();
  assert.equal(await page.getByText(/AgileTC 用例集 51/).count(),0);
  assert.deepEqual(log,['GET','GET','GET']);
});

test('任务中心区分执行、待出报告、受阻与已回写，不提前显示已完成',async t=>{
  const {page}=await open(t,{width:390});
  const items=['smoke_pending','remaining_pending','joint_api_pending','joint_api_finishing',
    'qa_report_pending','joint_api_failed','qa_completed','qa_report_publish_pending',
    'qa_report_link_pending','qa_confirmation_pending'].map((status,i)=>({
    id:String(i).repeat(64),title:'联测 '+i,status,updated_at:1700000000}));
  await page.route('**/requirement-design/design-tasks',route=>route.fulfill({json:{ok:true,items}}));
  await page.getByRole('button',{name:'全部导航'}).click();
  await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:'执行记录',exact:true}).click();
  const center=page.getByRole('region',{name:'用例任务中心'});
  await center.getByText('联测 4').waitFor();
  await center.locator('[data-group="处理中"]').click();
  assert.equal(await center.getByRole('link').count(),8);
  assert.match(await center.innerText(),/正在准备 QA 报告/);
  assert.match(await center.innerText(),/等待回读飞书链接/);
  await center.locator('[data-group="异常"]').click();
  assert.equal(await center.getByRole('link').count(),1);
  assert.match(await center.innerText(),/接口回归失败/);
  await center.locator('[data-group="已完成"]').click();
  assert.equal(await center.getByRole('link').count(),1);
  assert.match(await center.innerText(),/QA 验证已回写/);
});

test('同步提交回包丢失且进度暂未变化，只允许先重新查询',async t=>{
  const pendingDesign=deliverySample();
  const {page}=await open(t,{pendingDesign,search:'?workbench_view=home&requirement_command='+pendingDesign.id});
  const action=page.getByRole('button',{name:'核对原用例并继续回填飞书'});
  await action.waitFor();
  const log=[];
  await page.route('**/requirement-design/command**',route=>{
    const method=route.request().method();
    log.push(method);
    return method==='POST'?route.abort():route.fulfill({json:{ok:true,...pendingDesign}});
  });
  await action.click();
  await page.getByText(/尚未查到新的回执/).waitFor({timeout:2000});
  assert.equal(await action.isEnabled(),false);
  await page.getByRole('button',{name:'重新读取原任务'}).click();
  await page.waitForFunction(()=>!document.querySelector('.wi-delivery button').disabled);
  assert.deepEqual(log,['POST','GET','GET']);
});

test('任务中心区分接口查看权限，受限用户仍能打开原任务',async t=>{
  const {page}=await open(t,{width:390,access:['ui.view','platform.configure']});
  const item={id:'a'.repeat(64),title:'受限联测',status:'joint_api_failed',updated_at:1700000000};
  await page.route('**/requirement-design/design-tasks',route=>route.fulfill({json:{ok:true,items:[item]}}));
  await page.getByRole('button',{name:'全部导航'}).click();
  await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:'执行记录',exact:true}).click();
  const center=page.getByRole('region',{name:'用例任务中心'});
  await center.getByText('受限联测').waitFor();
  assert.doesNotMatch(await center.innerText(),/接口回归失败/);
  assert.match(await center.getByRole('link').innerText(),/请打开原任务核对进度/);
});

test('切换到 EP7 后旧任务的飞书回执不得覆盖新需求，刷新保留新任务',async t=>{
  const id='a'.repeat(64),other='b'.repeat(64);
  const ep7={id:other,title:'EP7 耗材',design_story_id:'654',status:'awaiting_materials',
    selection:{version_case_design:true,planning_version_id:'23'},
    materials:[{source:'prd',status:'blocked',reason:'prd_document_required'}]};
  const pendingDesign={...ep7,id,title:'EPONE 调试',design_story_id:'123',status:'completed',materials:[],
    design_node:'completed',case_count:41,agiletc_url:'http://qa-agiletc.gongfudou.com/caseManager/1/3807/undefined/0'};
  const item={...storyItem(),title:ep7.title,commands:{design_cases:ep7}};
  const {page,nav}=await open(t,{pendingDesign,search:'?workbench_view=home&requirement_command='+id,
    versionResponses:[[storyVersion(item)]]});
  const form=page.locator('.workbench-command-form');
  await form.getByText(/3807 · 41 条/).waitFor({timeout:4000});
  const writes=[];
  page.on('request',r=>{if(r.method()==='POST')writes.push(r.url());});
  let release;
  const pending = new Promise(resolve=>{release=resolve;});
  await page.route('**/command/feishu-status*',async route=>{
    await pending;
    await route.fulfill({json:{id,status:'checked',story:'123',expected_version:'23',current_version:'23',
      version_issue:null,design:{status:'completed',owner:'assigned'},sync_receipt:{active:['旧流程']}}});
  });
  const started=page.waitForRequest(/feishu-status/);
  await form.getByText('重新核对飞书状态').click();
  await started;
  await page.route('**/command?id='+other,r=>r.fulfill({json:{ok:true,...ep7}}));
  await page.locator('.wb-queue-row').filter({hasText:item.title}).first().click({timeout:4000});
  release();
  await nav.getByRole('button',{name:'我的工作台'}).click();
  await form.getByText(/请在飞书补充需求文档/).waitFor({timeout:4000});
  assert.equal(new URL(page.url()).searchParams.get('requirement_command'),other);
  assert.doesNotMatch(await form.innerText(),/3807|旧流程|EPONE/);
  await page.reload();
  await form.getByText(/请在飞书补充需求文档/).waitFor({timeout:4000});
  assert.deepEqual(writes,[]);
});

test('同步回执按当前需求核对链接、完成时间和并行节点，轮询不抹掉只读结果',async t=>{
  const id='d'.repeat(64);
  const pendingDesign={id,status:'awaiting_materials',title:'新材料',design_story_id:'654',
    selection:{planning_version_id:'23',version_case_design:true}};
  const {page}=await open(t,{pendingDesign,width:390,search:'?workbench_view=home&requirement_command='+id});
  await page.route('**/command/feishu-status*',route=>route.fulfill({json:{
    id,status:'checked',story:'654',story_link:storyItem().link,current_version:'23',expected_version:'23',version_issue:null,
    design:{status:'completed',owner:'assigned'},sync_receipt:{link:'different',points:0.5,
      active:['QA测试环境验证','研发'],finished:'2026-12-26T09:15:31.373Z',state_updated:1796607499131}}}));
  const check=page.locator('.wb-feishu-snapshot');
  await page.getByText('重新核对飞书状态').click({timeout:4000});
  await check.getByText(/需求总状态未变化/).waitFor({timeout:4000});
  assert.match(await check.innerText(),/QA测试环境验证、研发/);
  assert.match(await check.innerText(),/与本任务不一致/);
  assert.match(await check.innerText(),/0.5 人天/);
  assert.equal(await check.getByText('查看飞书操作记录').getAttribute('href'),storyItem().link+'?tabKey=log#log');
  await page.waitForResponse(r=>r.url().includes('/command?id='+id),{timeout:17000});
  await page.waitForFunction(()=>document.querySelector('.wb-feishu-snapshot')?.textContent.includes('与本任务不一致'),null,{timeout:2000});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

test('版本列表错挂任务时清除旧地址和操作入口，不允许确认到其他需求',async t=>{
  const id='e'.repeat(64);
  const pendingDesign={id,status:'completed',design_story_id:'987',title:'错误的旧任务',design_node:'completed',
    selection:{version_case_design:true,planning_version_id:'23'}};
  const item={...storyItem(),commands:{design_cases:{id,status:'completed'}}};
  const {page,nav}=await open(t,{pendingDesign,versionResponses:[[storyVersion(item)]]});
  await page.locator('.wb-queue-row').filter({hasText:item.title}).first().click();
  await nav.getByRole('button',{name:'我的工作台'}).click();
  const form=page.locator('.workbench-command-form');
  await form.getByText(/任务与所选需求或版本不一致/).waitFor();
  assert.equal(new URL(page.url()).searchParams.has('requirement_command'),false);
  assert.equal(await form.locator('.workbench-command-links button').count(),0);
  assert.doesNotMatch(await form.innerText(),/错误的旧任务/);
});

test('标题需求在当前版本和待办首页显示，生成确认不提交同步',async t=>{
  const id='c'.repeat(64);
  const pendingDesign={id,title:'ep7波点耗材适配+rfid适配',design_story_id:'654',status:'awaiting_design_confirmation',
    selection:{version_case_design:true,planning_version_id:'23'},design_material_source:'feishu_title',
    confirmation_revision:'f'.repeat(64), materials:[{source:'title',status:'verified'}]};
  const item={...storyItem(),title:pendingDesign.title,commands:{design_cases:pendingDesign}};
  const top={...storyVersion(storyItem(),'66','智小白3D-v2.1.1'),updated_at:1796191200000,
    requirements:Array.from({length:9},(_,i)=>({...storyItem(),id:String(100+i),title:'其他待办'+i}))};
  const {page,nav}=await open(t,{pendingDesign, search:'?workbench_view=home&requirement_command='+id,
    versionResponses:[[top,storyVersion(item,'23','快速需求2026-12')]]});
  const form=page.locator('.workbench-command-form');
  const confirm=form.getByRole('button',{name:'按标题生成草稿'});
  await confirm.waitFor({timeout:3500});
  assert.doesNotMatch(await form.innerText(),/需求文档已读|先按需求文档生成/);
  const first=page.locator('.wb-queue-row').first();
  await first.waitFor({timeout:3500});
  assert.match(await first.innerText(),/ep7波点耗材适配/);
  const writes=[];
  page.on('request',r=>{if(r.method()==='POST')writes.push(new URL(r.url()).pathname);});
  await page.getByRole('button',{name:'查看版本进度',exact:true}).click();
  await page.locator('.workbench-version-detail-heading').getByText('快速需求2026-12').waitFor({timeout:3500});
  assert.match(await page.locator('.workbench-version-stories').innerText(),/按标题生成/);
  await nav.getByRole('button',{name:'我的工作台',exact:true}).click();
  await confirm.click();
  await form.getByText(/已确认按标题生成/).first().waitFor({timeout:3500});
  assert.deepEqual(writes,['/api/platform/requirement-design/command/confirm-prd-only']);
});

test('NPS command reports its actual blocker without routing to case generation', async t => {
  const {page} = await open(t);
  const title = 'NPS+问卷调研（APP、Pad）';
  const command = '帮我测一下 ' + title;
  const sent = [];
  await page.route('**/api/platform/requirement-design/command', async route => {
    sent.push(route.request().postDataJSON());
    if (sent.length === 1) return route.fulfill({status:400,json:{ok:false,error:'model_timeout'}});
    if (sent.length === 2) return route.fulfill({json:{ok:true,status:'requirement_not_found',intent:'run_tests'}});
    return route.fulfill({json:{ok:true,status:'command_story_policy_unconfigured',title,
      intent:'run_tests',nodes:['测试冒烟'],requirement_id:7227905793}});
  });
  await page.getByRole('textbox', {name:'输入需求测试指令'}).fill(command);
  const submit = page.getByRole('button', {name:'提交指令'});
  for (const text of ['指令解析超时','未找到可执行的需求','未能匹配自动执行范围']) {
    await submit.click();
    await page.getByText(text,{exact:false}).first().waitFor();
  }
  await page.getByText(/NPS.*测试冒烟.*未能匹配自动执行范围/).first().waitFor();
  assert.deepEqual(sent,[{command},{command},{command}]);
});

test('completed Feishu smoke needs a separate explicit click only without platform history', async t => {
  const {page} = await open(t);
  const title = 'NPS+问卷调研（APP、Pad）';
  const command = '帮我测一下 ' + title;
  const sent = [];
  const id = 'uib_' + '4'.repeat(32);
  await page.route('**/api/platform/requirement-design/command', async route => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({json:sent.length===1 ?
      {ok:true,status:'confirm_smoke_replay',title,auto_version:'2.1.0',smoke_confirmation:'ticket',
       auto_targets:[{label:'iPad',model:'iPad (A16)',build:'2.1.0 (49)',state:'待核验'}]} :
      {ok:true,status:'auto_smoke_exists',title,smoke_history:[id]}});
  });
  await page.getByRole('textbox', {name:'输入需求测试指令'}).fill(command);
  await page.getByRole('button', {name:'提交指令'}).click();
  const confirm = page.getByRole('button',{name:'确认补跑冒烟'});
  await confirm.waitFor();
  await page.getByText('iPad (A16) · 2.1.0 (49)').waitFor();
  assert.deepEqual(sent,[{command}]);
  await confirm.click();
  await page.getByRole('link',{name:'查看冒烟批次 44444444'}).waitFor();
  assert.equal(await confirm.count(),0);
  assert.deepEqual(sent,[{command},{command,confirm_smoke:'ticket'}]);
});

test('noon scan distinguishes queued drafts and missing materials without starting work', async t => {
  const dailyChecks = [{checked:1797225720,incomplete:true,items:[
    {title:'已准备',story:'42',reason:'queued'}, {title:'未匹配',story:'43',reason:'figma'},
    {title:'<img src=x>',story:'44',reason:'prd_access'}, {title:'原记录',story:'45',reason:'existing'}]}];
  const {page} = await open(t,{search:'?workbench_view=requirements',versionResponses:[[]],dailyChecks});
  const card = page.locator('details').filter({hasText:'每日用例检查'});
  await card.waitFor();
  assert.match(await card.innerText(), /新排队 1 · 已有记录 1 · 待处理 2/);
  assert.match(await card.innerText(), /飞书读取不完整/);
  assert.match(await card.innerText(), /未匹配到可用的 UI/);
  assert.equal(await card.locator('img').count(),0);
});

test('latest smoke result replaces primary links and keeps the previous report in history', async t => {
  const {page} = await open(t);
  const old = 'uib_' + '1a'.repeat(16), latest = 'uib_' + '2b'.repeat(16);
  const title = 'NPS+问卷调研（APP、Pad）';
  await page.route('**/api/platform/requirement-design/command', async route => {
    const confirmed = route.request().postDataJSON().confirm_smoke === 'next';
    await route.fulfill({json:{ok:true,title,replay_after:'v',smoke_history:[old],
      status:confirmed ? 'auto_smoke_submitted' : 'confirm_smoke_replay',
      smoke_confirmation:'next', auto_targets:[{label:'iOS',state:'QA',batches:confirmed ? [latest] : []}]}});
  });
  await page.getByRole('textbox',{name:'输入需求测试指令'}).fill('帮我测一下 ' + title);
  await page.getByRole('button',{name:'提交指令'}).click();
  await page.getByRole('button',{name:'确认补跑冒烟'}).click();
  await page.locator('a[href="?ui_batch=' + latest + '"]').waitFor();
  const prior = page.locator('a[href="?ui_batch=' + old + '"]');
  assert.equal(await prior.isVisible(), false);
  await page.getByText(/历史冒烟批次/).click();
  assert.equal(await prior.isVisible(), true);
});

test('pause and resume update only the selected command and stop polling while paused', async t => {
  const {page} = await open(t);
  const id = 'f'.repeat(64), sent = [];
  const reply = paused => ({ok:true,id,title:'NPS',status:paused ? 'command_paused' : 'queued',
    pause_control:{action:paused ? 'resume' : 'pause',revision:paused ? 'paused' : 'start'}});
  await page.route('**/api/platform/requirement-design/command', route => route.fulfill({json:reply(false)}));
  await page.route('**/api/platform/requirement-design/command/pause', async route => {
    const body = route.request().postDataJSON();
    sent.push(body);
    await route.fulfill({json:reply(body.pause)});
  });
  await page.getByRole('textbox',{name:'输入需求测试指令'}).fill('帮我测一下 NPS');
  await page.getByRole('button',{name:'提交指令'}).click();
  await page.getByRole('button',{name:'暂停任务',exact:true}).click();
  await page.getByText(/已暂停 · 保留原任务和进度/).waitFor();
  await page.getByRole('button',{name:'继续任务',exact:true}).click();
  await page.getByRole('button',{name:'暂停任务',exact:true}).waitFor();
  assert.deepEqual(sent,[{id,pause:true,revision:'start'},{id,pause:false,revision:'paused'}]);
});

test('local waiting list opens a paused task even when version search has no result', async t => {
  const {page} = await open(t,{versionResponses:[[]]});
  const id = '23'.repeat(32);
  await page.route('**/api/platform/requirement-design/command/waiting', route =>
    route.fulfill({json:{ok:true,tasks:[{title:'已暂停的需求',id,story:'789',status:'command_paused',intent:'design_cases'}]}}));
  await page.getByRole('button',{name:'等待和暂停任务'}).click();
  const task = page.getByRole('link',{name:/已暂停的需求 #789/});
  assert.equal(await task.getAttribute('href'),'?workbench_view=home&requirement_command='+id);
});

test('manual daily check is explicit, joins running work and renders the final receipt', async t => {
  const {page}=await open(t,{search:'?workbench_view=requirements',versionResponses:[[],[],[]]});
  let posts=0, finished=false;
  await page.route('**/requirement-design/daily-check', async r=>{
    if (r.request().method()==='POST') {
      ++posts;
      assert.deepEqual(r.request().postDataJSON(),{});
      return r.fulfill({json:{ok:true,status:'running',joined:true}});
    }
    return r.fulfill({json:{ok:true,status:finished?'completed':'idle',daily_design:finished?
      [{checked:1797225720, items:[{story:'123',title:'手动检查示例',reason:'queued'}]}]:[]}});
  });
  await page.getByRole('button',{name:'刷新版本',exact:true}).click();
  const action=page.getByRole('button',{name:'立即检查并生成',exact:true});
  await action.waitFor({timeout:4000});
  assert.equal(posts,0);
  await action.dblclick();
  await page.getByText(/已有检查在进行/).waitFor({timeout:4000});
  assert.equal(await action.isDisabled(),true);
  finished=true;
  await page.getByText(/检查完成，生成进度/).waitFor({timeout:7500});
  assert.match(await page.locator('.workbench-versions').textContent(),/手动检查示例/);
  assert.equal(await action.isEnabled(),true);
  assert.equal(posts,1);
});

test('选择安装版本只在明确确认后提交所选的发包编号', async t => {
  const {page} = await open(t);
  const command = '帮我测一下 NPS+问卷调研（APP、Pad）';
  const sent = [];
  await page.route('**/api/platform/requirement-design/command', async route => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({json:sent.length===1 ?
      {ok:true,status:'confirm_smoke_replay',auto_version:'2.1.0',title:'NPS',smoke_confirmation:'t',
       ready_targets:1,auto_targets:[{label:'iPhone',model:'iPhone 13',build:'2.1.0 (84)',state:'待核验',can_install:true,
       choices:['274','275'].map(n=>({mid:'om_'+n,number:n,version:'2.1.0',code:'84',created:1,url:'https://www.pgyer.com/aaa'}))}]} :
      {ok:true,status:'auto_smoke_blocked',title:'NPS'}});
  });
  await page.getByRole('textbox',{name:'输入需求测试指令'}).fill(command);
  await page.getByRole('button',{name:'提交指令'}).click();
  const choice = page.getByRole('combobox',{name:'iPhone选择安装版本'});
  await choice.waitFor();
  const action = page.getByRole('button',{name:'确认安装并只读冒烟'});
  assert.equal(await action.isDisabled(),true);
  const replay = page.getByRole('button',{name:'确认补跑冒烟'});
  await choice.selectOption('om_275');
  assert.equal(await replay.isDisabled(),true);
  await choice.selectOption('');
  assert.equal(await replay.isDisabled(),false);
  assert.equal(await action.isDisabled(),true);
  await choice.selectOption('om_274');
  assert.deepEqual(sent,[{command}]);
  await Promise.all([page.waitForRequest('**/api/platform/requirement-design/command'),action.click()]);
  assert.deepEqual(sent,[{command},{command,confirm_smoke:'t',install_notice:'om_274'}]);
});

test('需求环境由服务端返回，预览只显示目标，说明冲突与执行环境不符均提示暂停', async t => {
  const {page} = await open(t);
  const command = '帮我测一下 配送免运费';
  const requests = [];
  const replies = [
    {preview:true, status:'prepare_and_run',test_environment:'qa'},
    {preview:true, status:'prepare_and_run',test_environment:'production'},
    {status:'test_environment_mismatch',test_environment:'production'},
    {status:'test_environment_unconfirmed'},
  ];
  await page.route('**/api/platform/requirement-design/command', async route => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({json:{ok:true,intent:'run_tests',title:'配送免运费',...replies.shift()}});
  });
  const form = page.locator('.workbench-command-form');
  const output = form.locator('.workbench-command-status');
  const preview = form.getByRole('button',{name:'预览计划'});
  const send = form.getByRole('button',{name:'提交指令'});
  await form.getByRole('textbox',{name:'输入需求测试指令'}).fill(command);
  await preview.click();
  await form.getByText('目标环境 · 测试环境（QA）').waitFor();
  assert.doesNotMatch(await form.innerText(), /已核验环境|环境核验通过/);
  await form.getByRole('button',{name:'＋ 测试说明'}).click();
  const note = form.getByRole('textbox',{name:'本次测试说明'});
  const prod = '使用线上环境测试';
  assert.match(await form.innerText(), /默认.*测试环境.*执行前.*核对.*使用线上环境测试/);
  assert.match(await form.innerText(), /线上测试仍需相应权限.*仅支持 QA 的飞书需求会暂停/);
  await note.fill(prod);
  await preview.click();
  await form.getByText('目标环境 · 线上环境').waitFor();
  await send.click();
  await output.getByText(/环境.*不匹配/).waitFor();
  assert.match(await form.innerText(), /目标环境 · 线上环境/);
  assert.match(await form.innerText(), /仅支持 QA，未改用 QA 代跑/);
  const conflict = '测试环境和线上环境都测';
  await note.fill(conflict);
  await send.click();
  await output.getByText(/无法确认目标环境/).waitFor();
  assert.doesNotMatch(await form.innerText(), /目标环境 · 线上环境|test_environment_/);
  assert.deepEqual(requests,[{command,preview:true},{command,preview:true,test_note:prod},
    {command,test_note:prod},{command,test_note:conflict}]);
});

test('接口任务仅发送本次测试说明，指令变更不沿用原线上要求', async t => {
  const {page}=await open(t);
  const requests=[];
  await page.route('**/api/platform/requirement-design/command', async route => {
    requests.push(route.request().postDataJSON());
    if(requests.length===1) return route.fulfill({status:400,json:{ok:false,error:'test_environment_mismatch'}});
    await route.fulfill({json:{ok:true,status:'prepare_api_tests',intent:'run_api_tests',test_environment:'qa'}});
  });
  const form=page.locator('.workbench-command-form');
  const input=form.getByRole('textbox',{name:'输入需求测试指令'});
  const command='执行订单接口测试';
  await input.fill(command);
  await form.getByRole('button',{name:'＋ 测试说明'}).click();
  await form.getByRole('textbox',{name:'本次测试说明'}).fill('使用线上环境测试');
  const send=form.getByRole('button',{name:'提交指令'});
  await send.click();
  await form.locator('.workbench-command-status').getByText(/环境.*不匹配/).waitFor();
  await input.fill('执行优惠券接口测试');
  await send.click();
  await form.getByText('目标环境 · 测试环境（QA）').waitFor();
  assert.deepEqual(requests,[{command,test_note:'使用线上环境测试'},{command:'执行优惠券接口测试'}]);
});

test('测试说明独立进入其他需求的计划，修改后不能复用确认', async t => {
  const {page} = await open(t);
  const command='帮我测一下 配送免运费';
  const requests=[];
  await page.route('**/api/platform/requirement-design/command', async route => {
    const body=route.request().postDataJSON();
    requests.push(body);
    await route.fulfill({json:{ok:true,status:'confirm_smoke_replay',title:'配送免运费',ready_targets:1,
      auto_targets:[],smoke_confirmation:'a',test_plan:{story:'12',text:'本轮免运费',
      items:[{kind:'临时规则',quote:'免运费',check:'核对运费为零'}]}}});
  });
  const input=page.getByRole('textbox',{name:'输入需求测试指令'});
  await input.fill(command);
  await page.getByRole('button',{name:'＋ 测试说明'}).click();
  const note=page.getByRole('textbox',{name:'本次测试说明'});
  await note.fill('本轮免运费');
  await page.getByRole('button',{name:'提交指令'}).click();
  await page.getByText('核对运费为零',{exact:true}).waitFor();
  assert.deepEqual(requests,[{command,test_note:'本轮免运费'}]);
  const replay=page.getByRole('button',{name:'确认补跑冒烟'});
  assert.equal(await replay.count(),1);
  await note.fill('订单优惠');
  assert.equal(await replay.count(),0);
  await note.fill('密码 example');
  await page.getByRole('button',{name:'提交指令'}).click();
  assert.equal(requests.length,1);
});

test('先查找再选择同名需求时，说明只发给选定的版本', async t => {
  const {page}=await open(t);
  const bodies=[];
  await page.route('**/api/platform/requirement-design/command', async route=>{
    const body=route.request().postDataJSON();
    bodies.push(body);
    await route.fulfill({json:body.lookup_design ? {ok:true,status:'design_matches',matches:
      ['123','456'].map((story,i)=>({story,link:'https://project.feishu.cn/test/story/detail/'+story,
        title:'配送',active:true,version:String(i+50)}))} : {ok:true,status:'version_design_already_completed'}});
  });
  await page.getByRole('textbox',{name:'输入需求测试指令'}).fill('配送');
  await page.getByRole('button',{name:'＋ 测试说明'}).click();
  await page.getByRole('textbox',{name:'本次测试说明'}).fill('测试账号 13800001234，本轮免运费');
  await page.getByRole('button',{name:'查找需求并生成用例'}).click();
  await page.getByRole('button',{name:'选择此需求'}).nth(1).click();
  const dialog=page.getByRole('dialog');
  assert.match(await dialog.innerText(),/本轮免运费/);
  assert.doesNotMatch(await dialog.innerText(),/13800001234/);
  await Promise.all([page.waitForRequest('**/api/platform/requirement-design/command'),
    dialog.getByRole('button',{name:'生成并同步用例'}).click()]);
  assert.deepEqual(bodies,[{command:'配送',lookup_design:true},
    {command:'https://project.feishu.cn/test/story/detail/456',version_case_design:'51',test_note:'测试账号 138****1234,本轮免运费'}]);
});

function npsTask(flow) {
  const phone = 'uib_' + '3'.repeat(32), tablet = 'uib_' + '4'.repeat(32);
  return {id:'c'.repeat(64),title:'NPS+问卷调研（APP、Pad）',status:'auto_smoke_submitted',
    intent:'run_tests',auto_targets:[{label:'iPhone',batches:[phone]}, {label:'Android 平板',batches:[tablet]}],
    smoke_results:{[phone]:'passed',[tablet]:'preflight_blocked'},nps_flow:flow};
}

test('NPS flow on a narrow workbench separates device, API and PC evidence and resumes only PC', async t => {
  const job = npsTask({revision:0,api:'not_started',pc:'pending',can_edit:true,can_import:false});
  const {page} = await open(t,{width:375, pendingDesign:job,search:'?workbench_view=home&requirement_command='+job.id});
  const card = page.getByRole('region',{name:'NPS 联测'});
  const button = name => card.getByRole('button',{name,exact:true});
  const sent = [];
  await page.evaluate(() => Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>window.copied=value}}));
  await page.route('**/api/platform/requirement-design/command/nps-flow',async route=>{
    sent.push(route.request().postDataJSON());
    Object.assign(job.nps_flow, [
      {revision:1,api:'queued',pc:'pending'},
      {revision:5,pc:'deferred'},
      {revision:6,pc:'queued'}
    ][sent.length-1]);
    await route.fulfill({json:{ok:true,nps_flow:job.nps_flow}});
  });
  await card.waitFor();
  assert.match(await card.innerText(),/iPhone.*通过/);
  assert.match(await card.innerText(),/Android 平板.*预检受阻/);
  assert.match(await card.innerText(),/22 笔/);
  assert.equal(sent.length,0);
  await button('预约接口与后台').click();
  await button('复制本机命令').click();
  const command = 'node deploy/web-acceptance/nps-workbench.cjs ' + job.id;
  assert.equal(await page.evaluate(()=>window.copied), command+' --listen');
  assert.equal(await card.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  Object.assign(job.nps_flow,{revision:4,api:'recorded',pc:'login_required',
    api_result:{batch:'QA-NPS-1234abcd',count:22,phone:8,tablet:14,questions:11}});
  await button('刷新联测').click();
  await card.getByText('待登录',{exact:true}).waitFor();
  assert.match(await card.innerText(),/手机 8.*平板 14/);
  await button('暂缓后台核对').click();
  await card.getByText('已暂缓',{exact:true}).waitFor();
  await button('仅补测后台').click();
  await button('复制本机命令').click();
  assert.equal(await page.evaluate(()=>window.copied),command+' --pc-only');
  assert.deepEqual(sent,[{id:job.id,action:'queue',revision:0},
    {id:job.id,action:'defer',revision:4},{id:job.id,action:'resume',revision:5}]);
  Object.assign(job.nps_flow,{revision:8,pc:'passed',pc_result:{status:'passed',passed:87,failed:0,blocked:0,matched:22},
    pc_detail:{rendered:22,checks:[{key:'keyword_matches',actual:[22],expected:[22],status:'passed'}]},
    nps_browser:{online:true,status:'reachable'}});

  await button('刷新联测').click();
  await card.getByText(/通过 87/).waitFor();
  await card.getByText('QA 网页入口可访问',{exact:true}).waitFor();
  await card.getByText('列表逐笔一致 22 / 22',{exact:true}).waitFor();
  await card.getByText(/本次后台核对/).click();
  await card.getByText(/页面反馈与提交样本/).waitFor();
  assert.match(await card.innerText(),/预检受阻/);
  assert.equal(await button('预约接口与后台').count(),0);
  assert.equal(await card.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
});

test('NPS flow ignores a stale response, hides commands without permission and never infers eligibility from title', async t => {
  const job = npsTask({revision:1,api:'not_started',pc:'pending',can_edit:false,can_import:false});
  const {page} = await open(t,{pendingDesign:job,search:'?workbench_view=home&requirement_command='+job.id});
  const card = page.getByRole('region',{name:'NPS 联测'});
  await card.waitFor();
  assert.deepEqual(await card.getByRole('button').allTextContents(),['刷新联测']);
  Object.assign(job.nps_flow,{can_edit:true,can_import:true});
  await card.getByRole('button',{name:'刷新联测'}).click();
  await card.getByText(/--import/).waitFor({state:'attached'});
  assert.equal(await card.getByRole('button',{name:'预约接口与后台'}).count(),0);
  Object.assign(job.nps_flow,{can_import:false});
  await card.getByRole('button',{name:'刷新联测'}).click();
  const path = '**/api/platform/requirement-design/command/nps-flow';
  await page.route('**/api/platform/requirement-design/command',route=>route.fulfill({
    json:{ok:true,status:'smoke_already_completed',title:'线盒'}
  }));
  let answer;
  const hold = new Promise(resolve=>answer=resolve);
  await page.route(path,async route=>{
    await hold;
    await route.fulfill({json:{ok:true,nps_flow:{...job.nps_flow,api:'queued',revision:2}}});
  });
  await Promise.all([page.waitForRequest(path),card.getByRole('button',{name:'预约接口与后台'}).click()]);
  await page.getByRole('textbox',{name:'输入需求测试指令'}).fill('帮我测一下多色线盒');
  answer();
  await page.getByRole('button',{name:'提交指令'}).click();
  await page.getByText(/飞书冒烟节点已结束/).waitFor();
  assert.equal(await card.count(),0);
  delete job.nps_flow;
  await page.goto(origin+'/task-manager.html?workbench_view=home&requirement_command='+job.id);
  await page.getByRole('link',{name:/查看本次冒烟批次/}).first().waitFor();
  assert.equal(await card.count(),0);
});

test('NPS flow never repeats an unconfirmed write and recovers via read-only refresh', async t => {
  const job = npsTask({revision:2,api:'not_started',pc:'pending',can_edit:true,can_import:false});
  const {page} = await open(t,{pendingDesign:job,search:'?workbench_view=home&requirement_command='+job.id});
  const card = page.getByRole('region',{name:'NPS 联测'});
  const sent = [];
  await page.route('**/api/platform/requirement-design/command/nps-flow',async route=>{
    sent.push(route.request().postDataJSON());
    Object.assign(job.nps_flow,{revision:4,api:'running',pc:'pending'});
    await route.fulfill({status:409,json:{ok:false}});
  });
  const queue = card.getByRole('button',{name:'预约接口与后台'});
  await queue.click();
  await card.getByText(/操作未确认/).waitFor();
  assert.ok(await queue.isDisabled());
  await card.getByRole('button',{name:'刷新联测'}).click();
  await card.getByText('执行中',{exact:true}).waitFor();
  assert.equal(await queue.count(),0);
  assert.equal(await card.getByText(/命令/).count(),0);
  Object.assign(job.nps_flow,{revision:5,api:'attention'});
  await card.getByRole('button',{name:'刷新联测'}).click();
  await card.getByText(/恢复已有完整回执/).waitFor();
  await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:undefined}));
  await card.getByRole('button',{name:'复制本机命令'}).click();
  await card.getByText(/手动复制/).waitFor();
  assert.equal(await card.locator('details[open] code').innerText(),'node deploy/web-acceptance/nps-workbench.cjs '+job.id);
  assert.equal(await queue.count(),0);
  assert.deepEqual(sent,[{id:job.id,action:'queue',revision:2}]);
});

test('NPS flow separates assisted history from smoke, describes stale totals and splits samples by client', async t => {
  const job = npsTask({revision:11,api:'recorded',pc:'passed',can_edit:false,can_import:false,
    api_result:{batch:'QA-NPS-1234abcd',count:22,phone:8,tablet:14,questions:11},
    pc_result:{status:'passed',passed:87,failed:0,blocked:0,matched:22},
    history:{at:'2026-12-30',pc_runs:2,pc_passed:87,refresh:{before:58,after:59},export_matched:22,drilldowns:5,
      checks:[1,2].map(i=>({finished:1798619601906+i,result:{passed:87},
        details:[{key:'api_sample_matches',actual:[22],expected:[22],status:'passed'}]})),
      mobile:['华为 P40 Pro','iPhone 13','荣耀平板','iPad A16'].map((device,i)=>({
        device,edition:i<2?'手机':'平板',score:i?i+6:null,action:i?'submit':'close',at:'2026-12-30 16:30:59'
      }))},
    samples:Array.from({length:22},(_,i)=>({sample:'QA-NPS-1234abcd-'+String(i+1).padStart(2,'0'),
      client:i<8?'phone':'tablet',scene:i<8?'stamp_home':'graffiti_edit',score:8,
      feature:i<8?'stamp':'graffiti',tag:'测试标签',version:'2.1.0'}))});
  const {page} = await open(t,{width:375,pendingDesign:job,search:'?workbench_view=home&requirement_command='+job.id});
  const card = page.getByRole('region',{name:'NPS 联测'});
  await card.waitFor();
  assert.equal(await card.locator('details[open]').count(),0);
  await card.locator('summary').filter({hasText:'协助核验'}).click();
  const text = await card.innerText();
  assert.match(text,/3 次提交.*1 次关闭/);
  assert.match(text,/华为 P40 Pro.*关闭/);
  assert.match(text,/iPad A16.*提交.*9 分/);
  assert.match(text,/2 次.*通过 87 项/);
  assert.match(text,/58.*刷新.*59/);
  assert.match(text,/导出.*22.*下钻.*5/);
  await card.locator('summary').filter({hasText:'第 2 次后台核验'}).click();
  assert.match(await card.innerText(),/实际 22.*预期 22/);
  assert.match(text,/Android 平板.*预检受阻/);
  await card.locator('summary').filter({hasText:'接口明细'}).click();
  await card.getByText(/QA-NPS-1234abcd-22/).waitFor();
  const rows = await card.innerText();
  assert.match(rows,/手机.*印章主页.*8 分/);
  assert.match(rows,/平板.*涂鸦编辑页.*8 分/);
  assert.equal(await card.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
});
