window.WorkbenchVersions = (() => {
  const states = {
    todo: '待我处理', running: '执行中', blocked: '执行受阻', waiting: '等待前置', done: '已完成',
  };
  const releaseStates = {
    not_started: '未启动', in_progress: '进行中', done: '已完成', frozen: '已冻结', closed: '已关闭',
  };
  const helper = window.WorkbenchCompanion;
  const {states:batchStates, names:platformNames, buildScope, releaseNumber} = helper;
  const pendingSubmissions = new Map();
  const taskNames = {
    design_cases: '用例设计', run_tests: '需求测试', regress_build: '指定包回归',
    qa_report: '单需求 QA 报告', run_api_tests: '接口测试',
  };
  const taskStates = {
    qa_report_publish_pending: '正在归档 QA 报告', qa_report_link_pending: '报告已提交，等待回读飞书链接',
    qa_confirmation_pending: '等待回读飞书完成时间',
    qa_report_pending: '执行已结束，正在准备 QA 报告',
    smoke_pending: '冒烟执行中', remaining_pending: '后续回归执行中',
    joint_api_finishing: '冒烟受阻，正在收集接口结果',
    queued: '已排队', awaiting_materials: '等待需求材料', awaiting_figma: '等待设计稿',
    awaiting_design_confirmation: '待确认是否按需求文档生成', prd_only_design_synced: '用例已同步，视觉验证待补',
    design_confirmation_required: '测试设计待确认材料范围',
    case_sync_target_missing: '用例已生成，等待绑定 AgileTC 用例集',
    prd_only_design_ready: '用例草稿已生成，等待确认同步',
    prd_only_sync_queued: '已确认无设计稿，等待同步',
    prd_sync_waiting_node: '已确认无设计稿，飞书设计节点开始后继续',
    agiletc_creation_pending: '等待确认 AgileTC 用例集的创建结果',
    agiletc_binding_ambiguous: '找到多个 AgileTC 用例集，请核对需求关联',
    agiletc_scope_mismatch: 'AgileTC 用例集与当前需求或目录不匹配',
    design_waiting_node: '用例已生成，等待飞书设计节点开始',
    design_node_pending: '用例已同步，等待飞书确认节点已完成',
    prd_design_coverage_pending: '用例已生成，覆盖待核对',
    design_running: '正在生成用例', design_busy: '等待生成资源', design_failed: '生成遇到错误，待重试',
    regression_unverified: '需核对独立的回归批次',
    completed: '已完成', version_design_already_completed: '飞书用例设计节点已完成',
    command_paused: '已暂停，可从原任务继续', auto_smoke_submitted:'冒烟已下发，请查看本次批次',
    auto_smoke_blocked:'冒烟预检受阻，未执行', auto_smoke_unverified:'冒烟执行记录待核对',
    awaiting_qa_build: '等待可测试的安装包', command_blocked: '任务受阻',
    awaiting_smoke_node: '等待飞书测试冒烟节点开启', case_review_node_unverified: '需求未配置独立评审节点',
    case_review_waiting: '等待评审节点开启', case_review_blocked: '等待用例审核',
    feishu_command_mapping_unconfigured: '等待配置需求执行范围', qa_report_mapping_missing: '等待配置飞书报告回写',
    lifecycle_blocked: '需求全流程受阻', lifecycle_pending: '需求全流程处理中',
    qa_completed: '已回写飞书', qa_report_ready: '已生成', qa_report_incomplete: '报告有未通过或未验证项',
    joint_api_pending: '等待接口结果', joint_api_blocked: '请核对本版接口范围和权限', joint_api_failed: '接口回归失败',
    api_awaiting_receipt: '等待本次接口执行记录',
    api_scope_unconfigured: '待绑定本版 QA 接口用例', api_not_applicable: '本版不涉及接口',
    api_generating: '生成接口用例中', api_executing: '执行中', api_passed: '通过',
    api_failed: '有用例未通过', api_generation_failed: '生成未完成', api_coverage_blocked: '断言覆盖待补齐',
  };
  const taskId = /^[a-f0-9]{64}$/;
  const apiExecutionId = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
  const issueUrl = /^https:\/\/project\.feishu\.cn\/[\w-]+\/[\w-]+\/detail\/[1-9]\d*$/;
  const agiletcUrl = /^http:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/\d+\/undefined\/0$/;
  const materialReasons = {
    prd_document_out_of_scope: 'PRD 尚未登记到工作台的读取范围',
    prd_document_scope_link_invalid: 'PRD 链接格式无效，请在需求中填写飞书文档或知识库页面的完整链接',
    prd_document_scope_host_mismatch: 'PRD 链接的域名与工作台配置不一致，请核对文档所属的飞书组织',
    prd_document_scope_host_unconfigured: '工作台的飞书文档域名未配置或无效，请联系管理员核对',
    prd_document_user_authorization_required: '飞书文档连接需要重新授权',
    prd_document_access_denied: '工作台账号缺少这篇 PRD 的查看权限',
    prd_document_embedded_sheet_access_denied: '工作台账号缺少 PRD 内嵌电子表格的读取权限',
    prd_document_embedded_image_access_denied: '工作台账号缺少 PRD 内嵌图片的读取权限',
    prd_document_blocks_invalid: '飞书未返回完整的文档块',
    prd_document_size_limit: '需求正文或内嵌材料超过读取容量，请核对材料大小',
    prd_document_embedded_row_size_limit: '表格单行含来源超过 900 字，请拆分长行并保留条件和结果',
    prd_document_embedded_image_size_limit: '图片超出安全处理范围，请提供可读的分图',
    prd_document_embedded_image_format: '图片格式不支持或图片损坏，请核对文档原图',
    prd_document_empty: 'PRD 正文为空',
    prd_document_required: '请在飞书填写具体需求描述或关联需求文档',
    prd_document_description_incomplete: '描述中有未读取的图片或富文本，请补充文字或关联正式文档',
    prd_document_field_unconfigured: '需求文档字段映射待核对',
    acceptance_text_required: '飞书工作项尚未填写 PRD 或验收描述',
    figma_frame_link_required: '当前飞书字段缺少有效的 Figma 画板链接',
    figma_frame_out_of_scope: 'Figma 画板未匹配到项目已配置的设计文件',
    figma_frame_unavailable: '当前设计版本未返回该画板',
    figma_image_limits: '画板图像仍超过导入限制，请选取具体的子画板',
    figma_export_unavailable: 'Figma 暂未返回画板图片',
    figma_frame_count_invalid: '设计稿画板数量超出本轮读取范围',
    requirement_description_required: '需求描述为空',
    figma_not_found: '在已授权范围内未找到匹配的设计稿',
    figma_file_inaccessible: '请核对 Figma 文件链接和平台账号的查看权限，授权后自动重试',
    figma_search_unavailable: '暂时无法读取 Figma，请稍后重试',
    figma_version_unverified: '找到同名画板，暂无法核对它对应的需求版本',
    figma_search_ambiguous: '找到多份候选设计稿，暂无法确定本需求对应的画板',
    figma_binding_changed: '飞书关联的画板与已核对的设计范围有差异',
  };

  function describeMaterial(row) {
    const label = {prd: '需求文档', description: '飞书需求描述', title: '飞书需求标题', figma: 'Figma'}[row.source] || '需求材料';
    const source = {feishu: '已核对飞书工作项里的设计链接', prd: '已在需求文档中找到设计稿',
      search: '已在授权 Figma 文件中找到设计稿'};
    const embedded = row.reason?.match(/^prd_document_embedded_(sheet|image|table)_/);
    const embeddedLabel = embedded && {sheet: '内嵌电子表格', image: '内嵌图片', table: '文档表格'}[embedded[1]];
    const status = row.status === 'blocked' || row.status === 'waiting'
      ? materialReasons[row.reason] || (embeddedLabel ? embeddedLabel + '读取受阻' : '读取暂时受阻')
      : row.status === 'verified' ? (row.source === 'title' ? '标题已读' : '正文已读') : source[row.origin] || '链接已核对';
    return label + ' · ' + status;
  }

  function compareVersions(left, right) {
    const first = releaseNumber(left.title);
    const second = releaseNumber(right.title);
    if (first && second) {
      return second[0] - first[0] || second[1] - first[1] || second[2] - first[2] ||
        right.updated_at - left.updated_at;
    }
    if (first || second) return first ? -1 : 1;
    return right.updated_at - left.updated_at;
  }

  function add(parent, tag, text = '', className = '') {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = className;
    parent.append(node);
    return node;
  }

  function button(parent, text, action, className = '') {
    const node = add(parent, 'button', text, className);
    node.type = 'button';
    node.onclick = action;
    return node;
  }

  function link(parent, name, href) {
    if (!href) return;
    const node = add(parent, 'a', name);
    node.href = href;
    if (href.startsWith('http')) {
      node.target = '_blank';
      node.rel = 'noopener noreferrer';
    }
  }

  function date(value) {
    if (!Number.isFinite(value)) return '';
    return new Intl.DateTimeFormat('zh-CN', {
      month: '2-digit', day: '2-digit', timeZone: 'Asia/Shanghai',
    }).format(value);
  }

  function counts(items) {
    const result = Object.fromEntries(Object.keys(states).map(key => [key, 0]));
    for (const item of items) if (item.status in result) result[item.status]++;
    return result;
  }

  function progress(parent, items) {
    const totals = counts(items);
    const bar = add(parent, 'span', '', 'workbench-version-bar');
    const legend = Object.entries(totals).filter(([, total]) => total > 0);
    bar.setAttribute('role', 'img');
    bar.setAttribute('aria-label', legend.map(([name, total]) => states[name] + ' ' + total + ' 项').join('，'));
    if (totals.done) {
      const segment = add(bar, 'span');
      segment.dataset.state = 'done';
      segment.style.flexBasis = (100 * totals.done / items.length) + '%';
    }
    const labels = add(parent, 'span', '', 'workbench-version-legend');
    for (const [name, total] of legend) {
      const label = add(labels, 'span', states[name] + ' ' + total);
      label.dataset.state = name;
    }
  }

  function renderMobileCases(cell, batch, uniqueBuild) {
    const counts = batch.case_counts;
    if (batch.status === 'preflight_blocked') {
      add(cell, 'span', '预检受阻，业务未执行');
      return;
    }
    if (!counts || !['passed','failed','blocked','incomplete','not_run'].every(key =>
        Number.isSafeInteger(counts[key]) && counts[key] >= 0)) return;
    const labels = {passed:'通过', failed:'失败', blocked:'受阻', incomplete:'未完成', not_run:'未执行'};
    add(cell, 'span', Object.keys(labels).filter(key => ['passed','failed'].includes(key) || counts[key])
      .map(key => labels[key] + ' ' + counts[key]).join(' · '), 'wb-run-counts');
    const titles = Array.isArray(batch.executed_titles) ? batch.executed_titles.filter(Boolean) : [];
    if (titles.length) add(cell, 'span', '已测示例 · ' + titles.slice(0,4).join('、'));
    const issues = Array.isArray(batch.concerns) ? batch.concerns.filter(Boolean) : [];
    const ids = new Map();
    for (const row of issues) ids.set(row.attempt_id, (ids.get(row.attempt_id) || 0) + 1);
    const archived = uniqueBuild && batch.settled === true && batch.archived === true &&
      batch.report_status === 'ready' && /^[a-f0-9]{64}$/.test(batch.report_revision || '');
    for (const issue of issues) {
      const attempt = issue.attempt_id;
      const title = issue.title || '未命名用例';
      if (archived && counts.failed && issue.status === 'failed' && ids.get(attempt) === 1 &&
          /^[A-Za-z0-9_-]{1,128}$/.test(attempt || '')) {
        const target = add(cell, 'a', '查看失败证据 · ' + title);
        window.WorkbenchProject.bindEvidence(target, batch.id, batch.report_revision, attempt);
      } else add(cell, 'span', (labels[issue.status] || '待核对') + ' · ' + title);
    }
  }

  function renderRun(container, run, scope, uniqueBuild = false) {
    const item = add(container, 'div', '', 'workbench-version-run wb-build');
    item.dataset.scope = scope;
    const build = add(item, 'div');
    const platform = platformNames[run.platform] || run.platform;
    const buildText = [platform && (['android', 'ios', 'pad'].includes(run.platform) ? platform + ' 真机' : platform), run.version,
      run.build && 'Build ' + run.build].filter(Boolean).join(' · ');
    add(build, 'strong', buildText || '真机构建');
    const info = [];
    if (scope !== 'current') info.push(scope === 'other' ? '其他版本' : '版本待核对');
    if (typeof run.installed === 'boolean') info.push(run.installed ? '安装已核对' : '等待确认安装结果');
    if (['blocked', 'smoke_preflight_blocked'].includes(run.status)) info.push('测试前的准备还没完成');
    if (info.length) add(build, 'span', info.join(' · '));
    for (const [phase, name] of [['smoke','冒烟'], ['regression','回归']]) {
      const cell = add(item, 'div');
      const batch = helper.checkedBatch(run, phase);
      if (!/^uib_[a-f0-9]{32}$/.test(batch?.id || '')) {
        add(cell, 'span', name + (batch ? ' · 批次关联待核对' : ' · 暂无可核对批次'));
        continue;
      }
      cell.dataset.state = batch.status;
      const label = ['running', 'queued', 'unverified'].includes(batch.status) ? '查看执行' : '查看报告';
      link(cell, [name, batchStates[batch.status] || '待核对', label].join(' · '), '?ui_batch=' + batch.id);
      if (scope === 'current') renderMobileCases(cell, batch, uniqueBuild);
      if(window.WorkbenchDelivery && scope==='current' && batch.settled && ['ios','android'].includes(run.platform)) {
        button(cell,'核对截图',()=>window.WorkbenchDelivery.open('visual',{batch_id:batch.id,platform:run.platform}),'trace-jump');
      }
      if (batch.defects?.length) add(cell, 'span', '飞书缺陷 ' + batch.defects.map(id => '#' + id).join('、'));
      else if (batch.defect_review && batch.status === 'failed') add(cell, 'span', '调查结果见执行报告');
    }
  }

  function renderApiRun(parent, command) {
    const ref = add(parent, 'div', '', 'wb-api-reference');
    add(ref, 'strong', '独立接口记录 · 仅供参考，不计入需求联测');
    const row = add(ref, 'div', '', 'workbench-version-run');
    add(row, 'strong', 'QA 接口测试 · '+helper.apiLabel(command));
    if(command.api_environment)add(row,'span','执行环境 · '+command.api_environment);
    if(command.updated_at)add(row,'span','更新于 '+new Date(command.updated_at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}));
    const resultStates = {PASSED: '通过', FAILED: '失败', BROKEN: '异常', BLOCKED: '受阻', SKIPPED: '跳过', CANCELLED: '取消'};
    const totals = new Map();
    for (const result of command.api_cases || []) {
      const label = resultStates[result.status] || '待核对';
      totals.set(label, (totals.get(label) || 0) + 1);
    }
    if (helper.apiStatus(command) === 'unverified' && (command.status === 'api_passed' || command.reason === 'api_receipt_unverified')) add(row, 'span', '接口执行证据待核对');
    else if (totals.size) add(row, 'span', [...totals].map(([label, total]) => total + ' ' + label).join(' · '));
    else add(row, 'span', taskStates[command.status] || '查看任务进度');
    if (apiExecutionId.test(command.api_execution_id || '')) {
      link(row, '查看接口执行报告', '/api-test/#/runs?executionId=' + command.api_execution_id);
    }
  }

  function selectDesign(host, item, version, task = item.commands?.design_cases) {
    const detail = {story:String(item.id), version:String(version.id), title:item.title, id:task?.id};
    host.closest('.ui-practice-page')?.dispatchEvent(new CustomEvent('workbench:select-story', {detail}));
    return detail.stillSelected;
  }

  function renderVersionDesign(next, item, version, onCommand) {
    const versionId = version.id;
    const designStep = (item.steps || []).find(step => step.phase === 'design' && step.mine && step.status !== 'done');
    if (!designStep || !issueUrl.test(item.link || '') || !/^[1-9]\d*$/.test(versionId) ||
        !hasPermission('platform.configure') ||
        !(currentAccessProfile?.is_superuser || currentAccessProfile?.scope?.ui_apps === '*')) return false;
    const receipt = item.commands?.design_cases;
    const reviews = item.steps.filter(step => step.phase === 'review');
    const hasReview = reviews.length === 1 && reviews[0].mine && reviews[0].status !== 'done' &&
      hasPermission('ui.execute');
    const key = JSON.stringify([currentAccessProfile.user_id, item.link, versionId]);
    const status = add(next, 'p', '', 'workbench-version-meta');
    status.setAttribute('aria-live', 'polite');
    const actions = add(next, 'div', '', 'workbench-version-links');
    const show = result => {
      const notice = !hasPermission('api.view') && helper.apiSpecific(result) ? '请打开原任务核对进度。' : helper.scopeNotice(result);
      const blocked = (result.materials || []).find(row => ['blocked', 'waiting'].includes(row.status));
      const canSelect = result.status === 'awaiting_design_confirmation' && helper.designSections(result).length > 0;
      const retry = helper.designFailure(result);
      status.textContent = [notice || helper.deliveryNotice(result) || helper.designProgress(result) || retry || (canSelect ? '待确认共享画布中的画板' : '') ||
        helper.titleChoice(result) || taskStates[result.lifecycle_status] || taskStates[result.status] || '用例任务待核对',
        result.design_only_recovery ? '只继续用例设计' : '',
        !retry && result.case_count ? '已生成 ' + result.case_count + ' 条用例' : '',
        blocked ? describeMaterial(blocked) : ''].filter(Boolean).join(' · ');
      actions.replaceChildren();
      if (taskId.test(result.id || '')) {
        link(actions, !notice && retry ? '打开原任务核对飞书状态' : !notice && canSelect ? '打开原任务选择画板' : helper.titleChoice(result) ? '打开标题需求任务' : '查看用例任务',
          '?workbench_view=home&requirement_command=' + result.id);
        if (notice || retry || helper.deliveryNotice(result)) return;
        helper.gapAction(actions, result, apiRequest, reply => {
          item.commands.design_cases = reply;
          show(reply);
          selectDesign(next,item,version,reply);
          window.setTimeout(() => poll(result.id),900);
        });
        if (hasReview && !result.design_gap_approval && !result.full_lifecycle && !result.design_only_recovery && !['prd_only_design_ready', 'prd_design_coverage_pending',
            'awaiting_design_confirmation','completed'].includes(result.status)) startButton(true);
        if (result.status === 'prd_only_design_ready' && taskId.test(result.prd_sync_confirmation_revision || '')) {
          const choice = helper.syncChoice(result);
          if (choice.note) status.textContent += ' · ' + choice.note;
          if (!choice.label) return;
          const approve = button(actions, choice.label, async () => {
            approve.disabled = true;
            try {
              const reply = await apiRequest('/platform/requirement-design/command/confirm-prd-sync', {
                method: 'POST', body: {id: result.id, revision: result.prd_sync_confirmation_revision},
              });
              if (!next.isConnected) return;
              item.commands.design_cases = reply;
              show(reply);
              selectDesign(next,item,version,reply);
              if (!helper.scopeNotice(reply)) window.setTimeout(() => poll(result.id), 1200);
            } catch (error) {
              if (next.isConnected) status.textContent = error.message || '确认未保存，请刷新版本进度后重试。';
            } finally {
              approve.disabled = false;
            }
          });
        }
      }
    };
    const poll = async id => {
      if (!next.isConnected) return;
      try {
        const result = await apiRequest('/platform/requirement-design/command?id=' + id);
        if (!next.isConnected) return;
        item.commands.design_cases = result;
        show(result);
        if (helper.scopeNotice(result) || helper.deliveryNotice(result)) return;
        if (!result.design_gap_revision && (helper.designPending(result) ||
            (result.full_lifecycle && !['qa_completed','lifecycle_blocked'].includes(result.status))))
          window.setTimeout(() => poll(id), helper.designPending(result) ? 4000 : 12000);
      } catch (_) {
        if (next.isConnected) {
          status.textContent = '已提交，暂时无法读取进度，正在重试。';
          window.setTimeout(() => poll(id),12000);
        }
      }
    };
    function startButton(fullLifecycle) {
      const start = button(actions, fullLifecycle ? '提交需求全流程' : '生成并同步用例', () => {
        if (pendingSubmissions.has(key)) return;
        const dialog = add(next, 'dialog', '', 'wb-submit-plan');
        const title = fullLifecycle ? '确认自动跟进这条需求' : '确认生成并同步用例';
        dialog.setAttribute('aria-label', title);
        add(dialog, 'h3', title);
        add(dialog, 'p', version.title + ' · ' + item.title);
        const list = add(dialog, 'ol');
        add(list, 'li', '读取需求文档和设计稿，检查表格、图片和测试点。没有文档时读取飞书描述。只有标题时，可确认按标题生成草稿，再单独确认同步。');
        add(list, 'li', '检查通过后同步到用例库，飞书节点开启后完成用例设计。');
        if (fullLifecycle) {
          add(list, 'li', '核对用例覆盖后完成飞书评审，等待匹配的测试包。');
          add(list, 'li', '启动真机冒烟时，同步运行本版已确认的 QA 接口用例。未绑定接口或缺少权限时，任务会暂停并提示原因。');
          add(list, 'li', '冒烟和接口核对完成后继续回归。生成报告，符合要求才会回写飞书。');
        } else add(list, 'li', '本次只提交用例设计，不启动真机测试。');
        const controls = add(dialog, 'div', '', 'workbench-version-links');
        button(controls, '取消', () => dialog.close()).autofocus = true;
        button(controls, fullLifecycle ? '确认自动跟进' : '确认生成并同步', () => {
          dialog.close();
          if (next.isConnected && !pendingSubmissions.has(key)) {
            void submit(selectDesign(next,item,version,null));
          }
        });
        dialog.onclose = () => { dialog.remove(); start.focus(); };
        dialog.showModal();
      });
      async function submit(stillSelected) {
        const controls = [...actions.querySelectorAll('button')];
        controls.forEach(control => { control.disabled = true; });
        status.textContent = fullLifecycle ? '正在提交需求全流程…' : '正在提交用例设计任务…';
        try {
          const request = apiRequest('/platform/requirement-design/command', {
            method: 'POST', body: {command: item.link, version_case_design: versionId,
              ...(fullLifecycle ? {full_lifecycle: true} : {})},
          });
          pendingSubmissions.set(key,request);
          const reply = await request;
          if (taskId.test(reply.id || '')) {
            item.commands ||= {};
            item.commands.design_cases = reply;
          }
          if (!next.isConnected) return;
          if (helper.scopeNotice(reply)) { show(reply); return; }
          if (!taskId.test(reply.id || '')) {
            status.textContent = taskStates[reply.status] || '任务未提交，请核对飞书需求和版本。';
            return;
          }
          show(reply);
          if (stillSelected?.()) selectDesign(next,item,version,reply);
          window.setTimeout(() => poll(reply.id), 1500);
        } catch (error) {
          if (next.isConnected) status.textContent = error.message || '提交失败，请重试。';
        } finally {
          pendingSubmissions.delete(key);
          controls.forEach(control => { control.disabled = false; });
        }
      }
    }
    if (pendingSubmissions.has(key)) {
      status.textContent = '这条需求正在提交中，请稍等。';
      pendingSubmissions.get(key).then(result => {
        if (!next.isConnected) return;
        if (taskId.test(result.id || '') || helper.scopeNotice(result)) show(result);
        else status.textContent = taskStates[result.status] || '请刷新版本确认提交结果。';
      }, () => { status.textContent = '提交结果暂时未知，请刷新版本确认。'; });
      return true;
    }
    if (receipt?.id) {
      show(receipt);
      if (helper.designPending(receipt) && taskId.test(receipt.id)) window.setTimeout(() => poll(receipt.id),900);
      return true;
    }
    status.textContent = designStep.status === 'todo'
      ? '生成用例，关联或新建 AgileTC 用例集。同步确认后完成飞书用例设计节点。'
      : '可以先生成用例，飞书设计节点开始后再同步并完成。';
    if (designStep.status === 'todo' && item.command_configured) {
      button(actions, '准备生成用例', () => onCommand('帮我生成这条需求的测试用例：' + item.link));
    }
    startButton(false);
    if (hasReview) startButton(true);
    else if (hasPermission('ui.execute')) add(next,'small', !reviews.length ?
      '飞书没有单独的评审节点，可以先完成用例设计。' :
      '自动跟进需要一个由你负责、尚未完成的评审节点。');
    link(actions, '打开飞书节点', item.link);
    return true;
  }

  function renderNextStep(row, item, latest, onCommand, version, assessment) {
    const next = add(row, 'section', '', 'workbench-version-next');
    next.setAttribute('aria-label', '下一步');
    add(next, 'h5', '下一步');
    const describe = text => add(next, 'p', text);
    const designJob = item.commands?.design_cases;
    const paused = [designJob,item.commands?.run_tests].filter(task => task?.status === 'command_paused' && taskId.test(task.id));
    for (const task of paused) {
      link(next, task === designJob ? '用例设计已暂停 · 打开原任务' : '冒烟已暂停 · 打开原任务',
        '?workbench_view=home&requirement_command=' + task.id);
    }
    if (paused.length && !assessment.active && !assessment.issue) return;
    const notice = helper.scopeNotice(designJob) || helper.deliveryNotice(designJob);
    if (notice && !assessment.issue) {
      describe(notice);
      if (taskId.test(designJob.id || '')) link(next, '查看原任务', '?workbench_view=home&requirement_command=' + designJob.id);
      if (issueUrl.test(item.link || '')) link(next,'打开飞书节点',item.link);
      return;
    }
    const designLink = hasPermission('api.view') && helper.apiDesignLink(item,assessment);
    if (designLink && !assessment.issue && !assessment.active &&
        (assessment.api || ['completed','qa_completed'].includes(designJob.status))) {
      describe(assessment.next);
      link(next,'核对接口场景和缺口',designLink);
      return;
    }
    const active = designJob?.full_lifecycle && taskId.test(designJob.id || '') && designJob.status !== 'qa_completed';
    if (active && !assessment.issue) {
      const problem = assessment.pending === designJob;
      if (!hasPermission('api.view') && helper.apiSpecific(designJob)) {
        describe('请打开原任务核对进度。');
      } else describe((problem ? '需要跟进 · ' : '平台自动跟进中 · ') +
        (problem ? assessment.next : taskStates[designJob.lifecycle_status] || taskStates[designJob.status] || '请查看任务进度'));
      link(next, '查看原任务', '?workbench_view=home&requirement_command=' + designJob.id);
      return;
    }
    if (!assessment.issue && renderVersionDesign(next, item, version, onCommand)) return;
    if (!assessment.issue && assessment.pending && taskId.test(assessment.pending.id || '') &&
        assessment.pending.status !== 'awaiting_materials' && assessment.pending !== item.commands?.run_api_tests) {
      describe(assessment.next + '，请打开原任务查看详情。');
      link(next,'查看原任务','?workbench_view=home&requirement_command=' + assessment.pending.id);
      return;
    }
    const receipt = latest?.[1];
    if (!assessment.issue && receipt?.status === 'awaiting_materials' && taskId.test(receipt.id || '')) {
      describe('测试所需的资料还没齐，补齐后平台会重新检查。');
      link(next, '查看缺少的材料', '?workbench_view=home&requirement_command=' + receipt.id);
      return;
    }

    const evidence = assessment.issue || assessment.active;
    if (evidence) {
      const {platform,batch} = evidence;
      const [copy, label] = {
        failed: ['批次显示失败，请打开报告核对失败步骤和最近一次结果。', '查看失败步骤'],
        preflight_blocked: ['测试开始前的检查有问题，报告里有具体原因。', '查看受阻原因'],
        blocked: ['有步骤暂时无法继续，报告里有具体原因。', '查看受阻原因'],
        interrupted: ['执行中断了，先查看停止在哪一步。', '查看中断原因'],
        running: ['正在执行，随时可以查看进度。', '查看执行进度'],
        queued: ['已经排队，可以查看任务状态。', '查看执行进度'],
      }[batch.status];
      describe(platform + ' ' + evidence.label + copy);
      link(next, label, '?ui_batch=' + batch.id);
      return;
    }

    const apiTests = assessment.api;
    if (hasPermission('api.view') && apiTests?.status === 'api_failed' && apiExecutionId.test(apiTests.api_execution_id || '')) {
      describe('有接口断言没通过，报告里可以对照预期值和实际响应。');
      link(next, '查看失败的接口断言', '/api-test/#/runs?executionId=' + apiTests.api_execution_id);
      return;
    }

    if (['api_generating', 'api_executing'].includes(apiTests?.status) && hasPermission('api.view') && taskId.test(apiTests.id || '')) {
      describe('接口测试正在运行，可以打开任务查看进度。');
      link(next, '查看接口测试进度', '?workbench_view=home&requirement_command=' + apiTests.id);
      return;
    }

    const manual = (item.steps || []).find(step => step.status === 'todo' && step.mine);
    const url = item.link;
    if (manual && issueUrl.test(url || '')) {
      if (manual.phase === 'qa' && !item.commands?.qa_report && item.command_configured &&
          hasPermission('platform.configure') && (currentAccessProfile?.is_superuser ||
            currentAccessProfile?.scope?.ui_apps === '*')) {
        describe('QA 验证进行中，先核对本版测试证据和缺陷。准备报告只会填入指令。');
        button(next,'填写报告指令', () => onCommand('生成 QA 报告 ' + url));
        link(next,'查看飞书验证节点',url);
        return;
      }
      if (manual.phase === 'review') {
        describe('请核对已有用例和需求的对应关系。评审时无需重新生成。');
        const caseUrl = item.agiletc_url || designJob?.agiletc_url || item.commands?.run_tests?.agiletc_url;
        if (agiletcUrl.test(caseUrl || '')) link(next, '查看待评审用例', caseUrl);
        if (taskId.test(designJob?.id || '')) link(next, '查看用例任务', '?workbench_view=home&requirement_command=' + designJob.id);
        link(next, '查看飞书评审节点', url);
        return;
      }
      const design = manual.phase === 'design';
      const canPrepare = item.command_configured && hasPermission('platform.configure') &&
        (currentAccessProfile?.is_superuser || currentAccessProfile?.scope?.ui_apps === '*') &&
        (design || (manual.phase === 'smoke' && item.status === 'todo' && hasPermission('ui.execute')));
      if (canPrepare) {
        describe('轮到你处理「' + manual.label + '」。可以先看计划，确认范围后再提交。');
        const command = design ? '帮我生成这条需求的测试用例：' : '帮我测一下需求 ';
        button(next, {design:'准备生成用例', smoke:'准备冒烟计划'}[manual.phase],
          () => onCommand(command + url));
      } else {
        describe('轮到你处理「' + manual.label + '」，可以到飞书查看要求。');
        link(next, '打开飞书节点', url);
      }
      return;
    }

    if (assessment.gaps.length) {
      describe(assessment.next + ' · ' + assessment.gaps.map(g => g.platform + (g.label || '')).join('、'));
      return;
    }
    const statusText = {
      done: '分给你的测试节点都已完成。',
      waiting: item.steps?.find(step => step.mine && step.status !== 'done')?.phase === 'smoke' ?
        '等待测试冒烟节点开启，届时请核对安装包和需求版本。' : '目前还没轮到你处理，可以在下方查看飞书进度。',
      running: '测试正在处理，进度和结果会出现在这张卡片上。',
      blocked: '任务暂时无法继续，查看下方测试记录确认原因。',
    };
    describe(statusText[item.status] || '先查看下面的测试记录。');
  }

  function renderStrip(row, assessment, compact) {
    const strip = add(row, 'div', '', 'wb-review-strip');
    for (const {platform, entries} of assessment.results) {
      const group = add(strip, 'div', '', 'wb-review-end');
      add(group, 'strong', platform);
      if (entries.every(e => e.state === 'missing')) {
        add(group, 'span', assessment.current.length ? '无本版记录' : '暂无记录');
        continue;
      }
      for (const {label, state, batch, text} of entries) {
        const value = label + ' ' + (state === 'preflight_blocked' ? '预检受阻' : state === 'missing' ? '未见记录' : text);
        const chip = add(group, batch?.id ? 'a' : 'span', value);
        chip.dataset.result = state;
        if (batch?.id) {
          chip.href = '?ui_batch=' + batch.id;
          chip.setAttribute('aria-label', platform + ' ' + value);
          chip.title = platform + ' ' + label + ' · ' + text + '，打开执行批次';
        }
      }
    }
    if (assessment.apiState || assessment.apiMissing) {
      const api = add(strip, 'div', '', 'wb-review-end');
      add(api, 'strong', '接口');
      const label = assessment.apiMissing ? '未见本版联测记录' : helper.states[assessment.apiState] || batchStates[assessment.apiState];
      const chip = assessment.api ? button(api, label, () => reveal('[data-joint-api]'), 'wb-api-jump') : add(api, 'span', label);
      chip.dataset.result = assessment.apiState || 'missing';
      if (assessment.api) chip.setAttribute('aria-label', '查看接口' + label + '详情');
    }
    function reveal(selector) {
      if (row.dataset.collapsed === 'true') row.querySelector('.wb-story-toggle').click();
      const target = row.querySelector(selector);
      if (!target) return;
      target.tabIndex = -1;
      target.focus({preventScroll:true});
      target.scrollIntoView({block:'nearest'});
    }
    if (!compact) return;
    const id = (assessment.issue || assessment.active)?.batch.id;
    const action = add(strip, id ? 'a' : 'button', assessment.next, 'wb-review-action');
    if (id) action.href = '?ui_batch=' + id;
    else {
      action.type = 'button';
      action.onclick = () => {
        if (assessment.api && ['failed','blocked','unverified'].includes(assessment.apiState)) reveal('[data-joint-api]');
        else reveal(assessment.gaps.length ? '.workbench-version-evidence' : '.workbench-version-next');
      };
    }
  }

  function renderRequirement(parent, item, onCommand, version, assessment, compact) {
    const row = add(parent, 'article', '', 'workbench-version-story');
    const heading = add(row, 'div', '', 'workbench-version-story-heading');
    add(heading, 'h4', item.title);
    const tag = add(heading, 'span', item.status === 'done' ? '个人节点完成' : states[item.status] || '待核对', 'workbench-version-badge');
    tag.dataset.state = item.status;
    if (compact || assessment.api || assessment.apiGap || assessment.current.length) renderStrip(row, assessment, compact);
    function details() {

      const commands = {...item.commands};
      const reference = {...item.reference_commands};
      if (!hasPermission('api.view')) {
        delete commands.run_api_tests;
        delete reference.run_api_tests;
      }
      const latest = Object.entries(commands).sort(([, left], [, right]) => (right.updated_at || 0) - (left.updated_at || 0))[0];
      const previous = Object.entries(reference).sort(([, left], [, right]) => (right.updated_at || 0) - (left.updated_at || 0))[0];
      if (item.materials) {
        const sourceStates = {linked:'已关联', missing:'未关联', unknown:'待核对'};
        const materials = add(row, 'div', '', 'workbench-version-links workbench-version-meta');
        for (const [key, label] of [['prd', '需求文档'], ['figma', 'UI 设计稿']]) {
          add(materials, 'span', label + ' · ' + (sourceStates[item.materials[key]] || '待核对'));
        }
      }
      const target = releaseNumber(version.title);
      const runs = item.runs || [];
      const matching = assessment.current;
      renderNextStep(row, item, latest, onCommand, version, assessment);
      if(window.WorkflowTrace) button(row,'查看测试全程',event=>window.WorkflowTrace.show(event.currentTarget,version,item),'trace-jump');
      if(window.WorkbenchDelivery && item.id && version.project && version.id && hasPermission('ui.view')) {
        button(row,'核对网页测试',()=>window.WorkbenchDelivery.open('web',{
          requirement_id:String(item.id),version_id:String(version.id),project:version.project,title:item.title,
        }),'trace-jump');
      }
      const share = add(row, 'details', '', 'wb-story-share');
      add(share, 'summary', '整理进度发给同事');
      share.ontoggle = () => {
        if (!share.open) return;
        share.querySelectorAll(':scope > :not(summary)').forEach(el => el.remove());
        const field = add(share, 'textarea');
        field.setAttribute('aria-label','可复制的需求进度');
        field.readOnly = true;
        field.value = helper.summary(item, version, helper.assessment(item, version, hasPermission('api.view')), version.readAt);
        field.rows = field.value.split('\n').length + 1;
        const controls = add(share,'div','','workbench-version-links');
        const note = add(controls,'span','仅生成文字，复制前请核对接收人和内容。');
        note.setAttribute('role','status');
        button(controls,'复制进度', async () => {
          try {
            await navigator.clipboard.writeText(field.value);
            note.textContent = '已复制，可以粘贴到飞书。';
          } catch (_) {
            field.focus();
            field.select();
            note.textContent = '已选中文字，请使用系统复制。';
          }
        });
      };

      const workflow = add(row, 'section', '', 'workbench-version-pane');
      const current = (item.current_nodes || []).join('、');
      add(workflow, 'h5', '飞书进度');
      if (current) add(workflow, 'p', '当前节点 · ' + current, 'workbench-version-meta');
      if (item.workflow_status && item.workflow_status !== item.status) {
        add(workflow, 'p', '我的飞书节点 · ' + (states[item.workflow_status] || '待核对'), 'workbench-version-meta');
      }
      if (item.steps?.length) {
        const stages = add(workflow, 'ol', '', 'workbench-version-steps');
        stages.setAttribute('aria-label', '测试节点');
        for (const step of item.steps) {
          const stage = add(stages, 'li');
          stage.dataset.state = step.status;
          add(stage, 'strong', step.label);
          add(stage, 'span', step.status === 'done' ? '已完成' : step.mine && step.status === 'todo' ? '待我处理' :
            step.mine ? '待开始' : '非本人负责');
        }
      }
      const resources = add(workflow, 'div', '', 'workbench-version-links');
      const url = item.link;
      if (issueUrl.test(url || '')) link(resources, '飞书需求', url);
      const caseUrl = item.agiletc_url || item.commands?.run_tests?.agiletc_url || item.commands?.design_cases?.agiletc_url;
      if (agiletcUrl.test(caseUrl || '')) link(resources, 'AgileTC 用例', caseUrl);
      if (!current && !item.steps?.length && !resources.childElementCount) add(workflow, 'p', '暂无飞书节点信息', 'workbench-version-meta');

      const actions = add(row, 'section', '', 'workbench-version-pane');
      add(actions, 'h5', '测试任务');
      const controls = add(actions, 'div', '', 'workbench-version-links');
      if (latest && taskId.test(latest[1].id || '')) {
        const [intent, receipt] = latest;
        link(controls, '查看当前测试任务', '?workbench_view=home&requirement_command=' + receipt.id);
        const status = !hasPermission('api.view') && helper.apiSpecific(receipt) ? '' :
          helper.scopeNotice(receipt) || helper.deliveryNotice(receipt) || helper.designFailure?.(receipt) || helper.titleChoice(receipt) || taskStates[receipt.status];
        add(actions, 'p', [taskNames[intent], status].filter(Boolean).join(' · '), 'workbench-version-meta');
        if (receipt.status === 'awaiting_materials') {
          for (const material of (receipt.materials || []).filter(check => check.status === 'blocked')) {
            add(actions, 'p', describeMaterial(material), 'workbench-version-meta');
          }
          add(actions, 'p', '材料补齐后，原任务会自动重新检查。', 'workbench-version-meta');
        }
      }
      if (previous && taskId.test(previous[1].id || '')) {
        const [intent, receipt] = previous;
        link(controls, (taskNames[intent] || '测试任务') + '记录（版本待核对）',
          '?workbench_view=home&requirement_command=' + receipt.id);
      }
      if (/^[a-f0-9]{64}$/.test(item.design?.source || '') && item.design.status === 'design_completed') {
        link(controls, '用例设计记录', '?design_source=' + item.design.source);
      }
      if (actions.childElementCount === 2 && !controls.childElementCount) actions.remove();
      else if (!controls.childElementCount) controls.remove();

      const evidence = add(row, 'section', '', 'workbench-version-pane workbench-version-evidence');
      add(evidence, 'h5', '测试结果');
      const joint = assessment.api;
      const apiTests = commands.run_api_tests;
      for (const run of matching) {
        const unique = matching.filter(other => other.platform === run.platform).length === 1;
        renderRun(evidence, run, 'current', unique);
      }
      if (runs.length || assessment.gaps.length || joint || item.required_platforms?.length) {
        for (const {key} of assessment.results) {
          if (!matching.some(run => run.platform === key)) {
            add(evidence,'p',platformNames[key] + ' · 暂无本版冒烟和回归记录，是否执行仍需核对。','workbench-version-meta');
          }
        }
      }
      const other = runs.filter(run => !matching.includes(run));
      if (other.length) {
        const references = add(evidence, 'details', '', 'wb-references');
        add(references, 'summary', '其他版本或版本待核对 · ' + other.length + ' 条构建，仅供参考');
        for (const run of other) renderRun(references, run, buildScope(run, target));
      }
      if (!matching.length && runs.length) {
        add(evidence, 'p', '暂无可确认属于本版的真机批次。', 'workbench-version-meta');
      }
      if (hasPermission('api.view')) {
        if (joint) window.WorkbenchProject.renderJoint(evidence, joint);
        else add(evidence, 'p', '接口 · 未见本版联测记录，请核对需求关联的接口用例。', 'workbench-version-meta');
        const designLink = helper.apiDesignLink(item,assessment);
        if (designLink && !row.querySelector('a[href$="#api-design"]')) link(evidence,'核对接口场景和缺口',designLink);
        if (apiTests) renderApiRun(evidence, apiTests);
      }
      const qa = commands.qa_report;
      if (taskId.test(qa?.id || '')) {
        const report = add(evidence, 'div', '', 'workbench-version-run');
        add(report, 'strong', '单需求 QA 报告');
        if (qa.evidence_changed) add(report,'span','原报告已关联，执行证据有变化，请重新核对');
        else if (taskStates[qa.status]) add(report, 'span', taskStates[qa.status]);
        link(report, '查看 QA 报告任务', '?workbench_view=home&requirement_command=' + qa.id);
      }
      if (evidence.childElementCount === 1) add(evidence, 'p', '暂无与本需求和版本关联的执行结果。', 'workbench-version-meta');
      if (!qa && item.command_configured && issueUrl.test(url || '') && hasPermission('platform.configure') &&
          (currentAccessProfile?.is_superuser || currentAccessProfile?.scope?.ui_apps === '*')) {
        button(evidence, '准备 QA 报告', () => onCommand('生成 QA 报告 ' + url));
      }
    }
    if (!compact) details();
    return {row, details};
  }

  function attach(page, current, onCommand) {
    if (!hasPermission('ui.view')) return;
    const panel = add(page, 'section', '', 'workbench-project workbench-versions');
    panel.dataset.workbenchAreas = 'requirements';
    const header = add(panel, 'header', '', 'workbench-versions-heading');
    const title = add(header, 'div');
    add(title, 'h2', '我的版本');
    add(title, 'p', '飞书项目 · 近 30 天更新的版本及我负责的需求');
    let loaded = false;
    let refreshAfterDelivery = false;
    let busy = false;
    let selectedKey;
    let selectedStatus = 'all';
    let versions = [];
    let jumpToTodo = false;
    const refresh = button(header, '刷新版本', () => load());
    header.style.flexWrap = 'wrap';
    const scanAction = button(header, '立即检查并生成', () => scanDaily(true));
    const scanState = add(panel, 'div', '', 'workbench-version-notice');
    scanState.setAttribute('role', 'status');
    const scanHelp = '仅检查我负责的设计节点。材料齐全的新需求会自动生成，审核通过且覆盖达 95% 后同步用例和飞书，符合条件的评审一并处理。';
    scanAction.title = scanHelp;
    scanAction.hidden = scanState.hidden = true;
    let scanPoll, scanVersion = 0, hasLocalReceipt = false;
    function forgetDaily() {
      ++scanVersion;
      clearTimeout(scanPoll);
      scanAction.hidden = scanState.hidden = true;
      scanState.textContent = '';
      hasLocalReceipt = false;
      showDaily([]);
    }
    async function scanDaily(start = false) {
      if (!current() || !hasPermission('platform.configure')) return;
      clearTimeout(scanPoll);
      const seq = ++scanVersion;
      scanAction.disabled = true;
      if (start) scanState.textContent = '正在提交检查…';
      try {
        const result = await apiRequest('/platform/requirement-design/daily-check',
          start ? {method:'POST', body:{}} : {});
        if (!current() || seq !== scanVersion) return;
        if (!['idle','running','completed','partial','failed','interrupted'].includes(result.status) ||
            result.ok === false) throw new Error();
        scanAction.hidden = scanState.hidden = false;
        if (result.status === 'running') {
          scanState.textContent = (result.joined ? '已有检查在进行，已接入当前进度' : '正在检查我的需求') +
            (result.story ? ' · 第 '+result.checked_count+' 条 · #'+result.story : '') +
            ' · 可以离开页面，检查会在后台继续';
          scanPoll = setTimeout(()=>scanDaily(), 4000);
          return;
        }
        scanAction.disabled = false;
        const outcome = {completed:'检查完成，生成进度请查看对应任务。', partial:'部分材料未能核对，请查看检查明细。',
          failed:'检查失败，已创建的任务会保留，可重试。', interrupted:'上次检查中断，可以重新检查，已有任务会跳过。'};
        scanState.textContent = (outcome[result.status] || '') + scanHelp;
        if (Array.isArray(result.daily_design)) {
          hasLocalReceipt = true;
          showDaily(result.daily_design);
        }
      } catch (error) {
        if (!current() || seq !== scanVersion) return;
        if ([401,403].includes(error?.status)) return forgetDaily();
        scanAction.disabled = false;
        if (!scanAction.hidden) {
          scanState.textContent = '暂时无法核对检查进度，请刷新查看。';
          scanPoll = setTimeout(()=>scanDaily(), 12000);
        }
      }
    }
    const notice = add(panel, 'p', '', 'workbench-version-notice');
    notice.setAttribute('role', 'status');
    const daily = add(panel, 'div', '', 'workbench-version-notice');
    daily.hidden = true;
    function showDaily(checks) {
      daily.replaceChildren();
      daily.hidden = !checks?.length;
      const reasons = {
        version:'请确认唯一规划版本', scope:'请核对应用和用例目录', changed:'请核对节点及负责人',
        prd:'缺少正式需求文档', prd_access:'需求文档或内嵌材料无法读取',
        ambiguous:'需选择对应画板', figma:'未匹配到可用的 UI 设计稿', unavailable:'材料核对暂时失败',
        prd_link:'请使用飞书 Wiki 或新版文档的正式链接', prd_type:'文档类型不支持，请核对正式 PRD',
        prd_size:'文档或内嵌材料过大，请核对原文', prd_tenant:'文档不属于当前飞书企业',
        figma_scope:'设计稿超出当前可读范围，请核对项目及文件', figma_access:'设计稿服务暂时不可用',
        figma_version:'设计稿与规划版本不符', attention:'原设计任务待处理'
      };
      for (const check of checks || []) {
        const when = new Date(check.checked*1000).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai',hour12:false});
        const todo = check.items.filter(item=>reasons[item.reason]);
        const queued = check.items.filter(item=>item.reason==='queued').length;
        const details = add(daily, 'details');
        details.open = Boolean(todo.length || queued || check.incomplete);
        add(details, 'summary', '每日用例检查 · '+when+' · 新排队 '+queued+' · 已有记录 '+
          (check.items.length-queued-todo.length)+' · 待处理 '+todo.length);
        if (check.incomplete) add(details, 'p', '飞书读取不完整，部分需求尚未核对。');
        for (const item of todo) add(details, 'p', item.title+'  #'+item.story+' · '+reasons[item.reason]);
        for (const item of check.items.filter(item=>item.reason==='queued')) {
          add(details, 'p', item.title+'  #'+item.story+' · 已加入设计队列，请在原任务查看最新进度');
        }
      }
    }
    const content = add(panel, 'div');
    const formatKey = version => [version.project, version.id].join(':');

    // This is the user's assignment list. It is not the scope of a release report.
    const queue = add(page, 'section', '', 'wb-queue');
    queue.dataset.workbenchAreas = 'home';
    queue.setAttribute('aria-label', '跨版本需求');
    const tools = add(queue, 'div', '', 'wb-queue-tools');
    const filters = add(tools, 'div', '', 'wb-queue-filters');
    filters.setAttribute('role', 'group');
    filters.setAttribute('aria-label', '筛选我的需求');
    const search = add(tools, 'input');
    search.type = 'search';
    search.placeholder = '搜需求、版本或粘贴飞书链接';
    search.setAttribute('aria-label', '搜索需求或版本');
    const info = add(queue, 'p', '', 'wb-queue-notice');
    info.setAttribute('role', 'status');
    const rows = add(queue, 'div', '', 'wb-queue-rows');
    const footer = add(queue, 'footer');
    let queueState;
    let queuePage = 0;
    const pageSize = 7;
    let assignments = [];
    let assignmentsSource;
    let checkedAt = '';
    let deepLink = location.hash.startsWith('#qa-story=') ? location.hash : '';
    let partial = false;
    let reviewReady = false;

    function openStory({item,version}) {
      if (!current()) return;
      selectedKey = formatKey(version);
      selectedStatus = 'all';
      jumpToTodo = false;
      page.dispatchEvent(new CustomEvent('workbench:section', {detail: 'requirements'}));
      selectDesign(page,item,version);
      render(item.id);
    }
    function showStoryMatches(text) {
      const target = helper.parse(text);
      const matches = helper.resolve(versions,target);
      const hint = add(rows, 'p', '', 'wb-match-hint');
      hint.setAttribute('role','status');
      hint.textContent = !target ? '请粘贴飞书项目的完整需求链接。' :
        !matches.length ? '在近 30 天你负责的版本中未找到这条需求，请核对账号、版本和节点负责人。' :
        matches.length > 1 ? '这条需求关联了多个版本，请选择要查看的版本。' :
        '已找到对应需求，打开后可以查看进度。';
      for (const match of matches) {
        const row = button(rows,'',() => openStory(match),'wb-queue-row');
        const label = add(row,'span');
        add(label,'strong', match.item.title);
        add(label,'small', match.version.title);
        add(row,'span', '查看进度','wb-queue-node');
      }
      if (target && !matches.length && hasPermission('platform.configure')) {
        button(footer, '直接在飞书查找用例设计需求', () => page.dispatchEvent(new CustomEvent('workbench:lookup-design',
          {detail:'https://project.feishu.cn/' + target.slug + '/story/detail/' + target.story})));
      }
      button(footer, '返回需求列表', () => {
        search.value = '';
        queuePage = 0;
        showQueue();
        search.focus();
      });
    }

    function currentEntry() {
      const id = new URLSearchParams(location.search).get('requirement_command');
      if (!taskId.test(id || '') || partial) return;
      const matches = [];
      for (const version of versions) for (const item of version.requirements) {
        if (item.commands?.design_cases?.id === id) matches.push({version,item});
      }
      if (matches.length === 1) return matches[0];
    }

    function locateVersion() {
      const entry = currentEntry();
      if (!entry) return;
      selectedKey = formatKey(entry.version);
      selectedStatus = entry.item.status === 'todo' ? 'todo' : 'all';
      jumpToTodo = false;
      render(entry.item.id);
    }
    page.addEventListener('workbench:locate-version', () => {
      if (loaded && current() && hasPermission('ui.view')) locateVersion();
    });

    function showQueue() {
      for (const node of filters.children) node.setAttribute('aria-pressed', String(node.dataset.filter === queueState));
      rows.replaceChildren();
      footer.replaceChildren();
      const text = search.value.trim();
      if (/^(https?:|#qa-story=)/i.test(text)) return showStoryMatches(text);
      if (!assignments.length) return;
      const query = text.toLowerCase();
      const results = assignments.filter(({item, version}) =>
        [item.title, item.id, version.title].some(text => String(text || '').toLowerCase().includes(query)));
      const matches = results.filter(({item,assessment}) => queueState === 'all' ||
        (queueState === 'follow' ? assessment.flag : item.status === queueState));
      const focused = currentEntry();
      if (focused) matches.sort((a,b)=>Number(b.item === focused.item)-Number(a.item === focused.item));
      if (query && results.length > matches.length) {
        button(footer, '查看全部状态的 ' + results.length + ' 条匹配需求', () => {
          queueState = 'all';
          queuePage = 0;
          showQueue();
          rows.querySelector('button')?.focus();
        });
      }
      const start = queuePage * pageSize;
      if (!matches.length) {
        add(rows, 'p', '没有符合条件的需求。');
        button(rows, '清除筛选', () => {
          queueState = 'all';
          search.value = '';
          queuePage = 0;
          showQueue();
          search.focus();
        });
        return;
      }
      const labels = add(rows, 'div', '', 'wb-queue-labels');
      for (const name of ['需求 / 版本', '当前节点', '我的状态', '下一步']) add(labels, 'span', name);
      for (const entry of matches.slice(start, start + pageSize)) {
        const {item, version, assessment} = entry;
        const row = button(rows, '', () => openStory(entry), 'wb-queue-row');
        const text = add(row, 'span');
        add(text, 'strong', item.title);
        add(text, 'small', version.title);

        const node = (item.current_nodes || []).join('、') ||
          item.steps?.find(step => step.mine && step.status === 'todo')?.label;
        add(row, 'span', node || '待核对', 'wb-queue-node');
        add(row, 'span', states[item.status] || '待核对', 'wb-status').dataset.state = item.status;
        add(row, 'span', assessment.next, 'wb-next-action' + (assessment.flag ? ' wb-follow' : ''));
      }
      const pages = Math.ceil(matches.length / pageSize);
      add(footer, 'span', '共 ' + matches.length + ' 条' + (pages > 1 ? '  ·  ' + (queuePage + 1) + ' / ' + pages + ' 页' : ''));
      if (checkedAt) add(footer, 'span', checkedAt + ' 同步', 'wb-synced');
      if (pages > 1) for (const [label, delta] of [['上一页', -1], ['下一页', 1]]) {
        const control = button(footer, label, () => {
          queuePage += delta;
          showQueue();
          rows.querySelector('button')?.focus();
        });
        control.disabled = queuePage + delta < 0 || queuePage + delta >= pages;
      }
    }

    function updateQueue(unique, priority) {
      assignments = [...unique.values()].map(entry => ({...entry,
        assessment:helper.assessment(entry.item, entry.version, hasPermission('api.view'))})).sort((a,b) => priority.indexOf(a.item.status) - priority.indexOf(b.item.status));
      const totals = counts(assignments.map(entry => entry.item));
      totals.follow = assignments.filter(entry => entry.assessment.flag).length;
      filters.replaceChildren();
      const focused = currentEntry();
      if (!queueState) queueState = focused?.item.status === 'todo' ? 'todo' :
        totals.blocked ? 'blocked' : totals.todo ? 'todo' : 'all';
      queuePage = 0;
      if (assignments.length) {
        for (const key of ['all', 'todo', 'follow', 'blocked', 'running', 'waiting', 'done']) {
          const total = key === 'all' ? assignments.length : totals[key];
          if (!total && !['todo','blocked',queueState].includes(key)) continue;
          const filter = button(filters, key === 'all' ? '全部' : key === 'follow' ? '需要跟进' : states[key], () => {
            queueState = key;
            queuePage = 0;
            showQueue();
          });
          if (key === 'follow') filter.title = '本版有测试问题或待确认的材料，可能也在其他状态下显示';
          filter.dataset.filter = key;
          add(filter, 'span', String(total));
        }
      }
      window.WorkflowTrace?.versions(page,{versions,partial,openStory,onCommand,checkedAt});
      window.WorkflowNavigation?.assignments(page, assignments, partial, openStory, versions, key=>{
        if(!current() || !hasPermission('ui.view') || !versions.some(version=>formatKey(version)===key))return;
        page.dispatchEvent(new CustomEvent('workbench:select-story'));
        selectedKey=key;
        selectedStatus='all';
        jumpToTodo=false;
        page.dispatchEvent(new CustomEvent('workbench:section',{detail:'requirements'}));
        render();
        panel.querySelector('.workbench-version-detail-heading')?.scrollIntoView({block:'start'});
      });
      const picker = page.querySelector('.desk-versions select');
      if (picker && focused) picker.value = formatKey(focused.version);
      tools.hidden = !assignments.length;
      showQueue();
    }
    tools.hidden = true;
    search.oninput = () => {
      queuePage = 0;
      showQueue();
    };

    function reviewControl(heading, version) {
      let box;
      const toggle = button(heading, '发布前核对', () => {
        if (box) {
          box.remove();
          box = null;
          toggle.setAttribute('aria-expanded','false');
          return;
        }
        if (!current() || busy || !reviewReady || !hasPermission('ui.view')) return;
        const review = helper.releaseReview(version, hasPermission('api.view'));
        box = document.createElement('section');
        box.className = 'wb-release-review';
        box.setAttribute('aria-label','发布前核对');
        heading.after(box);
        toggle.setAttribute('aria-expanded','true');
        if (!review) {
          add(box,'p','需求归属或版本范围不完整，请刷新版本后再核对。');
          return;
        }
        const bar = add(box,'div','','wb-release-head');
        add(bar,'strong',review.totals);
        button(bar,'整理核对清单',()=>{
          if (!current() || !reviewReady || !hasPermission('ui.view')) return;
          const fresh = helper.releaseReview(version,hasPermission('api.view'));
          if (!fresh) return;
          const output = box.querySelector('textarea') || add(box,'textarea');
          bar.after(output);
          output.setAttribute('aria-label','发布前核对清单');
          output.value = fresh.summary;
          output.rows = 8;
          output.readOnly = true;
          output.focus();
          output.select();
        });
        add(box,'small',review.scope + '　读取于 ' + version.readAt + '（北京时间）');
        const rows = add(box,'ol');
        for (const entry of review.rows) {
          const row = add(rows,'li');
          add(row,'span',entry.label).dataset.review = entry.kind;
          const note = add(row,'div');
          add(note,'strong',entry.title);
          add(note,'p',entry.detail || entry.action);
          add(note,'small','QA 报告 · ' + entry.report);
          button(row,'定位',()=>{
            const item = version.requirements.find(r => r.id === entry.id);
            if (current() && item && reviewReady && hasPermission('ui.view')) openStory({item,version});
          }).setAttribute('aria-label','定位 '+entry.title);
        }
      },'wb-review-toggle');
      toggle.setAttribute('aria-expanded','false');
      toggle.disabled = !reviewReady || versions.filter(other => formatKey(other) === formatKey(version)).length !== 1;
      if (toggle.disabled) toggle.title = '请先刷新，确认版本和需求的读取结果完整。';
    }

    function render(focusId) {
      content.replaceChildren();
      const unique = new Map();
      const priority = ['blocked', 'todo', 'running', 'waiting', 'done'];
      for (const version of versions) for (const item of version.requirements) {
        const key = version.project + ':' + item.id;
        if (!unique.has(key) || priority.indexOf(item.status) < priority.indexOf(unique.get(key).item.status)) {
          unique.set(key, {item, version});
        }
      }
      if (assignmentsSource !== versions) {
        updateQueue(unique, priority);
        assignmentsSource = versions;
      }
      if (!versions.length) return;
      const allCounts = counts(assignments.map(entry => entry.item));
      const summary = add(content, 'div', '', 'workbench-version-stats');
      for (const [label, value, state] of [
        ['近期版本', versions.length], ['我负责的需求', unique.size],
        ['待我处理', allCounts.todo, 'todo'], ['个人任务受阻', allCounts.blocked, 'blocked'],
      ]) {
        const metric = state && value ? button(summary, '', () => {
          selectedStatus = state;
          selectBestVersion(true);
        }, 'workbench-version-metric') : add(summary, 'div');
        if (metric.tagName === 'BUTTON') {
          metric.setAttribute('aria-label', state === 'todo' ? '跳到有待办的版本' : '跳到执行受阻的版本');
        }
        if (state) metric.dataset.state = state;
        add(metric, 'strong', String(value));
        add(metric, 'span', label);
      }

      const layout = add(content, 'div', '', 'workbench-version-layout');
      const nav = add(layout, 'nav', '', 'workbench-version-nav');
      nav.setAttribute('aria-label', '版本列表');
      const list = add(layout, 'section', '', 'workbench-version-detail');

      function select(version, moveFocus = false) {
        const activeKey = formatKey(version);
        for (const node of nav.children) node.setAttribute('aria-pressed', String(node.dataset.version === activeKey));
        list.replaceChildren();
        const heading = add(list, 'div', '', 'workbench-version-detail-heading');
        const info = add(heading, 'div');
        const name = add(info, 'h3', version.title);
        if (moveFocus) {
          name.tabIndex = -1;
          name.focus();
        }
        add(info, 'p', version.requirements.length + ' 条我负责的需求');
        if (issueUrl.test(version.link || '')) {
          link(heading, '飞书版本', version.link);
          if (hasPermission('platform.configure') &&
              (currentAccessProfile?.is_superuser || currentAccessProfile?.scope?.ui_apps === '*')) {
            button(heading, '准备版本测试报告', () => onCommand('生成版本测试报告：' + version.link));
          }
        }
        reviewControl(heading, version);
        const filters = add(list, 'div', '', 'workbench-version-filters');
        const search = add(list, 'input', '', 'wb-release-search');
        search.type = 'search';
        search.placeholder = '搜索本版需求、编号或构建号';
        search.setAttribute('aria-label', search.placeholder);
        search.addEventListener('input', renderItems);
        const items = add(list, 'div', '', 'workbench-version-stories');
        filters.setAttribute('role', 'group');
        filters.setAttribute('aria-label', '按需求状态筛选本版本');
        const local = counts(version.requirements);
        const reviews = new Map(version.requirements.map(item =>
          [item, helper.assessment(item, version, hasPermission('api.view'))]));
        const byState = (item, state) => state === 'all' || (state === 'follow' ? reviews.get(item).flag :
          state === 'gap' ? reviews.get(item).gaps.length > 0 : item.status === state);
        for (const [state, label] of Object.entries({all: '全部需求', follow:'需跟进', gap:'证据待补', ...states, done:'个人节点完成'})) {
          const total = local[state] ?? version.requirements.filter(item => byState(item, state)).length;
          if (!['all', 'todo'].includes(state) && !total && selectedStatus !== state) continue;
          const filter = button(filters, label, () => {
            selectedStatus = state;
            renderItems();
          });
          filter.setAttribute('aria-label', label + ' ' + total + ' 条');
          add(filter, 'span', String(total), 'workbench-version-filter-count').setAttribute('aria-hidden', 'true');
          filter.dataset.filter = state;
        }
        function renderItems() {
          for (const node of filters.children) node.setAttribute('aria-pressed', String(node.dataset.filter === selectedStatus));
          items.replaceChildren();
          const query = search.value.trim().toLowerCase();
          const shown = version.requirements.filter(item => byState(item, selectedStatus) &&
            (!query || [item.title, item.id, ...reviews.get(item).current.map(run => run.build)]
              .some(value => String(value || '').toLowerCase().includes(query))));
          if (focusId != null) shown.sort((a,b) => Number(b.id === focusId) - Number(a.id === focusId));
          for (const item of shown) {
            const compact = version.requirements.length > 2;
            const {row, details} = renderRequirement(items, item, onCommand, version, reviews.get(item), compact);
            if (compact) {
              let rendered = false;
              const toggle = button(row.querySelector('.workbench-version-story-heading'), '', () => {
                if (row.dataset.collapsed === 'true') selectDesign(page,item,version);
                expand(row.dataset.collapsed === 'true');
              }, 'wb-story-toggle');
              function expand(open) {
                if (open && !rendered) {
                  details();
                  rendered = true;
                }
                row.dataset.collapsed = String(!open);
                toggle.textContent = open ? '收起' : '展开';
                toggle.setAttribute('aria-label', toggle.textContent + ' ' + item.title);
                toggle.setAttribute('aria-expanded', String(open));
              }
              expand(focusId != null && item.id === focusId);
            }
            if (focusId != null && item.id === focusId) {
              const heading = row.querySelector('h4');
              heading.tabIndex = -1;
              heading.focus({preventScroll:true});
              if (row === items.firstElementChild) heading.closest('.workbench-version-detail').scrollIntoView({block:'start'});
              else row.scrollIntoView({block:'start'});
              focusId = undefined;
            }
          }
          if (!shown.length) {
            const empty = query ? '没找到匹配的需求，请换个关键词或清除筛选。' : selectedStatus !== 'todo' ? '这个版本没有符合当前筛选条件的需求。' :
              allCounts.todo ? '这个版本当前没有需要你处理的需求。' : '已读取的版本里暂时没有你的待办。';
            add(items, 'p', empty, 'workbench-version-meta');
          }
        }
        renderItems();
      }

      for (const version of versions) {
        const tile = button(nav, '', () => {
          page.dispatchEvent(new CustomEvent('workbench:select-story'));
          selectedKey = formatKey(version);
          if (['gap','follow'].includes(selectedStatus)) selectedStatus = 'all';
          select(version);
        }, 'workbench-version-tile');
        tile.dataset.version = formatKey(version);
        const heading = add(tile, 'span', '', 'workbench-version-tile-heading');
        add(heading, 'strong', version.title);
        const releaseStage = (version.stage_names || []).join('、');
        add(heading, 'span', releaseStage || releaseStates[version.status] || '状态待核对',
          'workbench-version-badge');
        const completed = counts(version.requirements).done;
        add(tile, 'span', '个人节点进度 · ' + completed + ' / ' + version.requirements.length + ' 完成' + (date(version.updated_at) ? ' · ' + date(version.updated_at) + ' 更新' : ''),
          'workbench-version-meta');
        progress(tile, version.requirements);
      }
      function selectBestVersion(jump) {
        const active = versions.find(version => formatKey(version) === selectedKey) || versions[0];
        const target = jump && !active.requirements.some(item => item.status === selectedStatus) ?
          versions.find(version => version.requirements.some(item => item.status === selectedStatus)) || active : active;
        if (jump) selectedKey = formatKey(target);
        select(target, jump);
      }
      selectBestVersion(jumpToTodo);
      jumpToTodo = false;
    }

    async function load() {
      if (busy || !current()) return;
      busy = refresh.disabled = true;
      void scanDaily();
      reviewReady = false;
      content.querySelector('.wb-release-review')?.remove();
      const priorReview = content.querySelector('.wb-review-toggle');
      if (priorReview) {
        priorReview.disabled = true;
        priorReview.setAttribute('aria-expanded','false');
      }
      notice.textContent = info.textContent = '正在读取飞书版本和测试进度…';
      try {
        const result = await apiRequest('/platform/requirement-design/my-versions', {timeoutMs:45000});
        if (!current()) return;
        if (result.ok === false || (result.status !== 'not_connected' && !Array.isArray(result.versions))) throw new Error();
        checkedAt = Number.isFinite(result.checked_at) ? new Date(result.checked_at).toLocaleTimeString('zh-CN', {
          timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false,
        }) : '';
        partial = ['not_connected','partial'].includes(result.status);
        const readAt = checkedAt ? new Date(result.checked_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}) : '';
        reviewReady = result.status === 'ready' && result.ok !== false && Number.isSafeInteger(result.checked_at)
          && result.checked_at > 0 && Boolean(readAt);
        if (!hasLocalReceipt) showDaily(result.daily_design);
        versions = (result.status === 'not_connected' ? [] : result.versions || []).map(v=>({...v,readAt})).sort(compareVersions);
        const initialEntry = !loaded && !deepLink && !selectedKey && !jumpToTodo ? currentEntry() : null;
        if (initialEntry) {
          selectedKey = formatKey(initialEntry.version);
          selectedStatus = initialEntry.item.status === 'todo' ? 'todo' : 'all';
        }
        if (deepLink) {
          const target = helper.parse(deepLink);
          const matches = helper.resolve(versions, target);
          const original = deepLink;
          deepLink = '';
          if (matches.length === 1 && !partial && page.dataset.workbenchView === 'home') openStory(matches[0]);
          else {
            search.value = original;
            render();
          }
        } else render(initialEntry?.item.id);
        loaded = true;
        notice.textContent = result.status === 'not_connected' ? '当前账号尚未绑定飞书项目。' :
          result.status === 'partial' ? '部分版本暂时无法读取，可刷新重试。' :
          !versions.length ? '近 30 天没有查到你负责的版本需求。' :
          Number.isFinite(result.checked_at) ? '同步于 ' + new Date(result.checked_at).toLocaleString('zh-CN', {
            timeZone: 'Asia/Shanghai', hour12: false,
          }) : '';
        info.textContent = !versions.length || ['not_connected','partial'].includes(result.status) ? notice.textContent : '';
      } catch (error) {
        if (!current()) return;
        if ([401, 403].includes(error?.status) || !hasPermission('ui.view')) {
          // A revoked view must not retain cards, hidden results or their old actions.
          forgetDaily();
          versions = [];
          selectedKey = queueState = undefined;
          selectedStatus = 'all';
          jumpToTodo = false;
          search.value = deepLink = checkedAt = '';
          loaded = false;
          render();
          notice.textContent = info.textContent = '当前无法访问版本需求，已清除上次读取的内容。';
          window.WorkflowNavigation?.unavailable(page, notice.textContent);
          return;
        }
        notice.textContent = info.textContent = loaded ? '刷新失败，仍显示上次读取的需求。' : '版本进度暂时无法读取。';
        window.WorkflowTrace?.clear(page, '版本读取失败，请刷新记录。');
        if (!loaded) {
          window.WorkflowNavigation?.unavailable(page, notice.textContent);
          const summary = page.querySelector('.desk-summary');
          if (summary) button(summary, '重试加载需求', load);
        }
        button(info, '重新读取', load);
      } finally {
        busy = refresh.disabled = false;
        fillLabels();
        if (refreshAfterDelivery && current() && hasPermission('ui.view')) {
          refreshAfterDelivery = false;
          void load();
        }
      }
    }

    page.addEventListener('workbench:section-selected', event => {
      // The overview and a deep-linked command are independent. Never wait for a
      // polling task to finish before loading the visible release and queue cards.
      if (!loaded && ['home','requirements','history','issues'].includes(event.detail)) void load();
    });
    page.addEventListener('workbench:design-delivered', () => {
      if (!current() || !hasPermission('ui.view')) return;
      if (busy) refreshAfterDelivery = true;
      else void load();
    });
    page.addEventListener('workbench:trace-refresh',()=>{ if(current() && hasPermission('ui.view')) void load(); });
    // Join the read-only lookup to the same account's live version list. A title
    // is a display hint only. The command always submits the original release ID.
    let pendingLabels = null;
    function fillLabels() {
      if (!pendingLabels || !current()) return;
      const callback = pendingLabels;
      pendingLabels = null;
      callback(versions);
    }
    page.addEventListener('workbench:design-labels', event => {
      if (!current() || typeof event.detail !== 'function') return;
      pendingLabels = event.detail;
      if (loaded && !busy) fillLabels();
      else if (!busy) void load();
    });
    page.addEventListener('workbench:find-story', event => {
      if (!current() || !helper.parse(event.detail)) return;
      if (!loaded || busy) {
        deepLink = event.detail;
        if (!busy) void load();
        return;
      }
      const matches = helper.resolve(versions,helper.parse(event.detail));
      if (matches.length === 1 && !partial) return openStory(matches[0]);
      search.value = event.detail;
      queuePage = 0;
      showQueue();
      rows.scrollIntoView({block:'center'});
    });
    page.addEventListener('workbench:overview', () => {
      if (!loaded) void load();
    });
    return () => {
      if (!current()) return;
      selectedStatus = 'todo';
      jumpToTodo = true;
      page.dispatchEvent(new CustomEvent('workbench:section', {detail: 'requirements'}));
      if (loaded) render();
    };
  }

  return {attach, describeMaterial, renderApiRun};
})();
