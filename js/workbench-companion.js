// Pure rules used by the workbench. Opening a story only selects a visible row.
globalThis.WorkbenchCompanion = (() => {
  const id = /^[1-9]\d{0,19}$/;
  const story = /^https:\/\/project\.feishu\.cn\/([a-zA-Z0-9_-]{1,128})\/story\/detail\/([1-9]\d{0,19})\/?(?:[?#][^\s]*)?$/;
  const fragment = /^#qa-story=([a-zA-Z0-9_-]{1,128})\/([1-9]\d{0,19})(?:\/([1-9]\d{0,19}))?$/;
  const base = 'https://qa-workbench.gongfudou.com/task-manager.html?workbench_view=home';
  const validBatch = batch => /^uib_[a-f0-9]{32}$/.test(batch?.id || '');
  const names = {android:'Android',ios:'iOS',pad:'Pad',windows:'Windows',web:'Web'};
  const states = {not_applicable:'不适用',passed:'通过', failed:'失败', running:'执行中', queued:'排队中',
    unverified:'待核对', cancelled:'已取消', interrupted:'已中断', blocked:'暂时无法继续', preflight_blocked:'预检受阻，业务未执行'};
  const phases = [['smoke','冒烟'], ['regression','回归']];
  const attention = new Set(['failed','preflight_blocked','interrupted','blocked']);
  const tasks = {
    draft_writeback_conflict:'核对用例同步进度', joint_api_blocked:'核对本版接口范围与执行权限', joint_api_failed:'查看失败的接口',
    awaiting_materials:'补齐需求材料', awaiting_figma:'补充设计稿', awaiting_design_confirmation:'确认是否先按需求文档生成',
    case_sync_target_missing:'关联用例集', prd_only_design_ready:'确认用例是否可以同步',
    prd_design_coverage_pending:'核对遗漏的测试点', case_review_blocked:'核对评审意见',
    design_failed:'查看生成失败原因', design_confirmation_required:'确认要使用的材料',
    feishu_command_mapping_unconfigured:'设置要测哪些功能', qa_report_mapping_missing:'设置报告在飞书中的位置',
    lifecycle_blocked:'查看自动测试暂停原因', command_blocked:'查看任务暂停原因',
    qa_report_incomplete:'查看报告中未通过或尚未验证的内容', api_failed:'查看失败的接口',
    smoke_blocked:'检查冒烟结果', regression_failed:'检查回归失败原因', regression_unverified:'核对独立的回归批次',
    version_design_scope_changed:'任务范围未核实，请核对原任务与飞书规划版本、设计节点及负责人', case_review_node_unverified:'核对飞书评审节点',
  };
  const scopeReasons = {
    planning_version_unverified:'飞书规划版本信息不完整，请核对需求中的规划版本字段',
    planning_version_ambiguous:'需求关联了多个规划版本，请核对本次测试所属的版本',
    planning_version_mismatch:'飞书规划版本与原任务所选版本不一致，请核对两边的版本',
    design_node_unverified:'无法确认唯一的用例设计节点，请核对飞书流程中的节点及标识',
    design_owner_unverified:'无法核实设计节点负责人，请核对负责人和同步账号的身份信息',
    design_owner_mismatch:'当前同步账号不在用例设计节点负责人中，请核对账号和节点分工',
    design_node_inactive:'用例设计节点的状态与本次操作不符，请核对飞书节点进度',
    design_scope_unverified:'无法唯一匹配项目和应用，请核对工作台的关联配置',
    design_story_unverified:'无法核实飞书需求详情，请核对需求链接和同步账号的访问权限',
  };
  const apiSpecific = receipt => [receipt?.status,receipt?.lifecycle_status,receipt?.reason]
    .some(s => /^(joint_)?api_/.test(s));
  function scopeNotice(receipt) {
    if (![receipt?.status, receipt?.lifecycle_status].includes('version_design_scope_changed')) return '';
    return scopeReason(receipt.reason);
  }
  function scopeReason(reason) {
    return typeof reason === 'string' && Object.hasOwn(scopeReasons, reason)
      ? scopeReasons[reason] : tasks.version_design_scope_changed;
  }
  function syncChoice(receipt) {
    const option = receipt.review_option;
    const review = !receipt.design_only_recovery && (option == null || option === 'active' || option === 'waiting');
    const hint = option === 'not_configured' ? '飞书流程没有独立评审节点' :
      option === 'completed' ? '评审节点已完成' : option === 'not_assigned' ?
      '评审负责人未匹配当前账号' : '未能确认唯一评审节点';
    if (receipt.full_lifecycle) {
      return review ? {label:'同步并继续全流程', note:'同步设计后将按原计划跟进评审、冒烟、接口和回归。'} :
        {note:hint + '，已暂停全流程，请重新核对飞书状态。'};
    }
    return {label:receipt.figma_frame_count > 0 ? '仅同步用例并完成设计' : '确认无设计稿并同步',
      review, note:review || receipt.design_only_recovery ? '' : hint + '，本次只完成设计。'};
  }
  function deliveryNotice(result) {
    if (result?.status !== 'draft_writeback_conflict') return '';
    switch (result.reason) {
      case 'case_link_unverified': return '没有读到可核实的用例链接栏，请核对设计节点和字段权限';
      case 'case_link_ambiguous': return '用例链接栏无法唯一确定，请核对字段配置';
      case 'case_link_inconsistent': return '需求页和节点的链接不一致，请刷新飞书后核对';
      case 'case_link_different': return '已有其他链接或格式不符，已保留原值';
      case 'case_link_finished': return '设计节点已结束，请核对原链接和交付记录';
      case 'case_link_agiletc_mismatch': return 'AgileTC 内容未通过回读，请核对原用例集';
      case 'feishu_case_link_unverified': return '飞书链接写入后未核实，请先回读再决定是否续办';
      default: return '用例同步暂停，请核对 AgileTC 内容和飞书链接';
    }
  }
  function designReason(reason) {
    if (typeof reason !== 'string') return '';
    const source = /^prd_inventory_(missing|invalid)_(p(?:[1-9][0-9]?|100)|v(?:[1-9]|[1-5][0-9]|60))$/.exec(reason);
    if (source) {
      const id = source[2].toUpperCase();
      const label = (id.startsWith('P') ? '文档段落 ' : '图片 ') + id;
      return '提取规则时' + (source[1] === 'missing' ? '遗漏了' + label : label + ' 的结果无效');
    }
    switch (reason) {
      case 'invalid_sources': return '提取的材料清单格式有误';
      case 'incomplete_prd_inventory': return '提取的需求规则不完整';
      case 'invalid_prd_inventory_source': return '提取的规则引用了未知材料';
      case 'invalid_rules': case 'invalid_operations_rules': return '提取的规则格式有误';
      case 'empty_prd_acceptance_rules': return '未能从材料提取可验证的规则';
      case 'model_timeout': return '生成用例时模型响应超时';
      case 'model_request_failed': return '生成用例时未能连接模型服务';
      case 'invalid_model_response': return '生成用例时模型返回格式有误';
      case 'response_too_large': return '生成用例时模型返回内容过长';
      case 'invalid_steps': return '生成的用例步骤缺失或格式有误';
      case 'invalid_expected': return '生成的用例缺少有效的预期结果';
      case 'invalid_precondition': return '生成的用例缺少有效的前置条件';
      case 'invalid_refs': case 'invalid_point_ids': case 'invalid_api_scenario_source':
        return '生成的用例未能对应到材料或测试点';
      case 'duplicate_case': return '生成的用例有重复';
      case 'empty_design': case 'incomplete_prd_cases': return '生成的用例不完整';
      case 'invalid_case': case 'invalid_cases': case 'invalid_case_plan': case 'invalid_prd_batch':
      case 'invalid_points': case 'invalid_title': case 'invalid_item': return '生成的用例内容或格式有误';
      case 'invalid_prd_review_rule': case 'invalid_prd_review_case':
        return '覆盖审计中规则与用例未能对应';
      case 'prd_audit_failed': case 'prd_audit_incomplete': return '用例覆盖审计未完成';
      default: return '';
    }
  }
  const validCaseUrl = url => typeof url === 'string' &&
    /^https?:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/[1-9]\d{0,19}\/undefined\/0$/.test(url);
  // The version card receives a compact projection. Historical command details
  // also carry the raw design, which can have failed before Feishu was closed.
  function unverifiedDelivery(receipt) {
    const approved = receipt?.design_gap_approval;
    const manual = approved?.manual_audit && receipt.manual_design_delivery &&
      receipt.manual_design_delivery === approved.revision && approved.design === receipt.design?.design_id &&
      receipt.design?.reason === 'prd_audit_incomplete';
    return receipt?.delivery_unverified === true ||
      (receipt?.selection?.version_case_design === true && receipt.status === 'completed' &&
       receipt.design_node === 'completed' && ((!manual && receipt.design?.status !== 'design_completed') ||
         !validCaseUrl(receipt.agiletc_url) || !Number.isSafeInteger(receipt.case_count) || receipt.case_count < 1));
  }
  function designFailure(receipt) {
    if (scopeNotice(receipt)) return '';
    if (unverifiedDelivery(receipt)) return '飞书设计节点已完成，平台用例和 AgileTC 同步结果待核实';
    if (receipt?.status === 'design_inputs_changed' && receipt.design_only_recovery === true) {
      return '需求文档、设计稿或飞书节点已变更，请重新核对飞书状态和验收口径，本次未同步';
    }
    if (receipt?.status !== 'design_failed') return '';
    return (designReason(receipt.reason) || '用例生成失败') + '，本次未同步';
  }
  // Only the latest scoped read can offer a design-only recovery. Never infer it from a saved job.
  const isRevision = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  function designRecovery(info, receipt) {
    const scope = info?.recovery;
    const version = info?.expected_version;
    const versions = scope?.planning_version_ids;
    const live = info?.current_versions;
    const node = scope?.design_node_id;
    if (receipt && (info?.id !== receipt.id || (!scopeNotice(receipt) && !designFailure(receipt)) ||
        (receipt.selection?.planning_version_id && receipt.selection.planning_version_id !== version))) return null;
    if (info?.status !== 'checked' || scope?.available !== true || typeof scope.prior_full_lifecycle !== 'boolean' ||
        info.design?.status !== 'active' || info.design.owner !== 'assigned' ||
        typeof node !== 'string' || !/^[A-Za-z0-9_-]{1,80}$/.test(node) ||
        !Array.isArray(versions) || !versions.includes(version) || new Set(versions).size !== versions.length ||
        !Array.isArray(live) || live.length !== versions.length ||
        !versions.every(v => typeof v === 'string' && id.test(v) && live.includes(v))) return null;
    if (versions.length === 1 ? (info.version_issue !== null || version !== info.current_version)
        : info.version_issue !== 'planning_version_ambiguous') return null;
    const request = {id:info.id, version, versions, node};
    if (!designFailure(receipt) && !Object.hasOwn(scope,'prd_revision') &&
        !Object.hasOwn(scope,'confirmed_notes')) return request;
    const notes = scope.confirmed_notes;
    if (!isRevision(scope.prd_revision) || !Array.isArray(notes) ||
        !notes.every(note => typeof note === 'string' && note.trim() && !/[\r\n]/.test(note))) return null;
    return {...request,prd_revision:scope.prd_revision,confirmed_notes:notes};
  }
  function designNotes(text, count) {
    const notes = text.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
    const available = Number.isInteger(count) && count >= 0 ? Math.max(0,100-count) : 100;
    if (notes.length > available) return {error:'原文和补充口径合计最多 100 段，本次最多可补充 ' + available + ' 条。'};
    const seen = new Set();
    for (const [index,note] of notes.entries()) {
      const label = '第 ' + (index+1) + ' 条';
      if (Array.from(note).length > 880) return {error:label + '超过 880 字，请精简后再提交。'};
      if (seen.has(note)) return {error:label + '与前面的口径重复，请合并后再提交。'};
      seen.add(note);
    }
    return {notes};
  }
  function designSections(receipt) {
    const sections = receipt?.figma_candidates;
    if (!Array.isArray(sections) || receipt.status !== 'awaiting_design_confirmation' || receipt.preview ||
        !isRevision(receipt.confirmation_revision) || receipt.prd_only_revision === receipt.confirmation_revision ||
        receipt.full_lifecycle || receipt.review_requested || receipt.joint_required ||
        !(receipt.design_only_recovery === true || receipt.selection?.version_case_design === true)) return [];
    return sections.filter(section => isRevision(section?.revision) &&
      typeof section.heading === 'string' && Array.isArray(section.members) &&
      Array.isArray(section.frames) && section.frames.length > 0 &&
      section.members.length === section.frames.length && new Set(section.members).size === section.members.length &&
      section.frames.every((frame,i) => typeof frame?.id === 'string' && /^\d+:\d+$/.test(frame.id) &&
        frame.id === section.members[i] && typeof frame.name === 'string'));
  }
  function parse(value) {
    const text = String(value || '').trim();
    const match = fragment.exec(text) || story.exec(text);
    if (!match) return null;
    return {slug:match[1], story:match[2], version:match[3] || ''};
  }
  function storyLink(item, version) {
    const target = parse(item.link);
    if (!target || target.story !== String(item.id) || !story.test(item.link)) return '';
    return base + '#qa-story=' + target.slug + '/' + target.story + (id.test(version.id) ? '/' + version.id : '');
  }
  function resolve(versions, target) {
    if (!target) return [];
    const result = [];
    for (const version of versions) {
      if (target.version && target.version !== String(version.id)) continue;
      for (const item of version.requirements) {
        const actual = parse(item.link);
        if (actual && story.test(item.link) && actual.slug === target.slug &&
            actual.story === target.story && String(item.id) === target.story) result.push({version,item});
      }
    }
    return result;
  }
  function releaseNumber(title) {
    const parts = [...String(title || '').matchAll(/(?:^|[^a-z\d.])v?(\d{1,8})\.(\d{1,8})\.(\d{1,8})(?![\d.])/gi)];
    if (parts.length === 1) return parts[0].slice(1).map(Number);
  }
  function buildScope(run, target) {
    const actual = releaseNumber(run.version);
    if (!target || !actual) return 'unknown';
    return target.join('.') === actual.join('.') ? 'current' : 'other';
  }
  function consistentCases(rows, coverage) {
    const cases = new Set(), scenarios = new Set();
    const counts = {PASSED:0, FAILED:0, UNVERIFIED:0};
    for (const row of rows) {
      if (!['PASSED','FAILED'].includes(row?.status)) return false;
      const id = row.execution_case_id;
      if (id != null) {
        if (typeof id !== 'string' || !id || id.trim() !== id || cases.has(id)) return false;
        cases.add(id);
      }
      // Earlier receipts can have neither a scenario summary nor any scenario rows.
      if (coverage == null) {
        if (row.scenarios != null) return false;
        continue;
      }
      if (!Array.isArray(row.scenarios) || !row.scenarios.length) return false;
      for (const scenario of row.scenarios) {
        if (typeof scenario?.id !== 'string' || !scenario.id.trim() || scenarios.has(scenario.id) ||
            typeof scenario.status !== 'string' || !Object.hasOwn(counts,scenario.status) || (row.status === 'PASSED' && scenario.status !== 'PASSED')) return false;
        scenarios.add(scenario.id);
        counts[scenario.status]++;
      }
    }
    return coverage == null || (coverage.total === scenarios.size && coverage.passed === counts.PASSED &&
      coverage.failed === counts.FAILED && coverage.unverified === counts.UNVERIFIED);
  }
  const pendingApi = () => ({joint:true,status:'api_awaiting_receipt',reason:'api_receipt_unverified'});
  const referenceApi = row => row && (row.reference_only || Object.hasOwn(row,'pilot_only') ||
    Object.hasOwn(row,'pilot_design_id') || isDebug(row));
  // Match the server's acceptance checks. Missing or contradictory evidence must
  // also remove execution links and ticket actions from the displayed receipt.
  function checkedJoint(result, parent) {
    if (!result || referenceApi(result) || referenceApi(parent) || referenceApi(parent?.api_design) ||
        referenceApi(parent?.lifecycle_execution) ||
        result.reason === 'api_receipt_unverified') return pendingApi();
    if (result.status === 'api_not_applicable' &&
        (typeof result.reason !== 'string' || !result.reason.trim())) return pendingApi();
    if (['api_passed','api_failed'].includes(result.status)) {
      const rows = result.api_cases;
      if (!runId.test(result.api_execution_id || '') || result.api_evidence_verified !== true ||
          !Array.isArray(rows) || !rows.length || !consistentCases(rows,result.api_scenario_coverage)) return pendingApi();
      if (result.status === 'api_passed') {
        if (!/^[a-f0-9]{64}$/.test(result.api_job_id || '') || rows.some(r => r.status !== 'PASSED' ||
            !r.execution_case_id || !Number.isSafeInteger(r.assertions_checked) || r.assertions_checked <= 0)) return pendingApi();
      } else if (!rows.some(r => r.status === 'FAILED')) return pendingApi();
    } else {
      if (result.api_evidence_verified || (result.api_cases != null && (!Array.isArray(result.api_cases) || result.api_cases.length)) ||
          result.api_scenario_coverage || (result.status === 'api_not_applicable' && result.api_execution_id)) return pendingApi();
      return {status:result.status,reason:result.reason};
    }
    return result;
  }
  function jointRun(item) {
    const {run_tests:run,design_cases:design} = item.commands || {};
    const commands = [run,design?.full_lifecycle && design].filter(Boolean)
      .sort((a,b) => (b.updated_at || 0) - (a.updated_at || 0));
    if (!commands.some(entry => entry.joint_required || entry.joint_api)) return;
    const [parent,previous] = commands;
    if (previous && (parent.updated_at || 0) === (previous.updated_at || 0)) return pendingApi();
    const result = checkedJoint(parent.joint_api,parent);
    if (result.api_execution_id && (!/^[a-f0-9]{64}$/.test(parent.id || '') || result.api_job_id !== parent.id)) return pendingApi();
    return {...result, id:parent.id, updated_at:parent.updated_at, joint:true};
  }
  function apiDesignLink(item, review) {
    if (!review.apiGap) return '';
    const design = item.commands?.design_cases;
    if (!design || referenceApi(design) || !/^[a-f0-9]{64}$/.test(design.id || '') || scopeNotice(design)) return '';
    return '?workbench_view=home&requirement_command=' + design.id + '#api-design';
  }
  const runId = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
  const isDebug = command => command.api_execution_source === 'online_debug' || command.api_execution_type === 'debug';
  function apiLabel(command) {
    if(isDebug(command))return '在线调试';
    if (command?.joint) return '需求接口回归';
    if(['scheduled','baseline_regression','regression'].includes(command.api_execution_type))return '接口回归';
    return '接口来源待核对';
  }
  function apiStatus(command) {
    if (command.status === 'api_not_applicable') return 'not_applicable';
    if (command.status === 'api_scope_unconfigured') return 'blocked';
    if (command.joint && ['api_failed','api_passed'].includes(command.status) &&
        command.api_evidence_verified !== true) return 'unverified';
    if (command.reason==='api_receipt_unverified') return 'unverified';
    const rows = Array.isArray(command.api_cases) ? command.api_cases : [];
    if (command.status === 'api_failed' || rows.some(c => ['FAILED','BROKEN'].includes(c.status))) return 'failed';
    if (rows.some(c => c.status === 'BLOCKED') ||
        ['api_generation_failed','api_coverage_blocked'].includes(command.status)) return 'blocked';
    if (['api_executing','api_generating'].includes(command.status)) return 'running';
    const validId = runId.test(command.api_execution_id || '');
    return command.status === 'api_passed' && command.api_evidence_verified === true && validId && rows.length && rows.every(r => r.status === 'PASSED')
      ? 'passed' : 'unverified';
  }
  function checkedBatch(run, phase) {
    const batch = run.batches?.[phase];
    if (run.unverified?.includes(phase) || (phase === 'regression' && validBatch(batch) &&
        batch.id === run.batches.smoke?.id)) return {status:'unverified'};
    if (!validBatch(batch)) return null;
    if (batch.status === 'passed' && (batch.settled === false || batch.archived === false ||
        batch.report_status === 'failed')) return {...batch,status:'unverified'};
    return batch;
  }
  function titleChoice(task) {
    return task?.status === 'awaiting_design_confirmation' &&
      (task.design_material_source === 'feishu_title' || task.materials?.some(m => m.source === 'title' && m.status === 'verified'))
      ? (task.prd_only_revision ? '已确认按标题生成，等待处理' : '按标题生成草稿') : '';
  }

  function assessment(item, version, includeApi) {
    const target = releaseNumber(version.title);
    const current = (item.runs || []).filter(run => buildScope(run, target) === 'current');
    const required = (item.required_platforms || []).filter(p => Object.hasOwn(names,p));
    const platforms = [...new Set([...(required.length ? required : ['android','ios']),
      ...current.map(run => run.platform).filter(p => Object.hasOwn(names,p))])];
    const issues = [], active = [], gaps = [];
    const started = current.length || item.commands?.qa_report ||
      item.steps?.some(s => ['smoke','qa'].includes(s.phase) && s.status === 'done');
    const results = platforms.map(key => {
      const runs = current.filter(run => run.platform === key);
      const platform = names[key];
      const entries = phases.map(([phase,label]) => {
        const batch = runs.length === 1 ? checkedBatch(runs[0],phase) : null;
        const state = runs.length > 1 ? 'conflict' : batch?.status || 'missing';
        const text = state === 'conflict' ? '需核对安装包' : state === 'missing' ? '暂无本版记录' :
          state === 'unverified' && batch.report_status === 'failed' ? '报告生成失败' :
          state === 'unverified' && batch.archived === false ? '报告待归档' : states[state] || '待核对';
        const entry = {platform,phase,label,batch,text,state};
        if (attention.has(state)) issues.push(entry);
        if (['running','queued'].includes(state)) active.push(entry);
        if (['unverified','conflict','cancelled'].includes(state) ||
            (state === 'missing' && started && required.includes(key))) gaps.push(entry);
        return entry;
      });
      return {platform,key,entries};
    });
    const api = includeApi && jointRun(item);
    const standalone = item.commands?.run_api_tests;
    const apiMissing = includeApi && !api;
    const independentFailure = apiMissing && standalone && !isDebug(standalone) && standalone.status === 'api_failed';
    // Legacy device batches can predate requirement commands. A matching batch
    // still calls for an API receipt or an explicit exemption, even after UI passed.
    const design = item.commands?.design_cases;
    const expected = started || standalone || item.commands?.run_tests ||
      (design?.full_lifecycle && !scopeNotice(design) && design.lifecycle_status !== 'awaiting_qa_build');
    const apiState = api ? apiStatus(api) : apiMissing && expected ? 'unverified' : api;
    const apiGap = apiState === 'unverified' || apiState === 'blocked';
    if (apiGap) gaps.push({platform:'API',phase:'api'});
    const commands = Object.entries(item.commands || {}).filter(([name,row]) => name !== 'run_api_tests' &&
      (includeApi || !apiSpecific(row)))
      .map(([,row]) => row).sort((a,b) => (b.updated_at || 0) - (a.updated_at || 0));
    const action = (item.steps || []).find(step => step.status === 'todo' && step.mine);
    const pending = commands.find(row => unverifiedDelivery(row) || (row !== design || design.full_lifecycle ||
      !(item.steps || []).some(step => step.phase === 'design' && step.status === 'done')) &&
      (tasks[row.lifecycle_status] || tasks[row.status]));
    // Keep every terminal state in the summary. Link to the later regression first
    // when the smoke batch also failed but regression was able to start.
    const issue = issues.find(entry => entry.phase === 'regression') || issues[0];
    let next, flag = false;
    if (issue) {
      next = '查看 ' + issue.platform + ' ' + issue.label + (issue.batch.status === 'failed' ? '失败原因' : '暂停原因');
      flag = true;
    } else if (apiState==='unverified' && api?.reason==='api_receipt_unverified') {
      next = '核对接口执行记录与环境';
      flag = true;
    } else if (['failed','blocked'].includes(apiState)) {
      const hints = {api_scenarios_required:'关联接口场景并补齐业务断言',api_scenarios_mismatch:'核对需求材料与接口场景',
        api_scope_unverified:'核对接口用例、测试环境和安装包',api_material_changed:'核对最新材料与接口场景',
        api_permission_denied:'核对接口查看和执行权限',api_scope_unconfigured:'核对本版接口范围与用例关联'};
      next = apiState === 'failed' ? '查看失败的接口' :
        Object.hasOwn(hints,api.reason) ? hints[api.reason] : '核对接口测试受阻原因';
      flag = true;
    } else if (independentFailure) {
      next = '核对独立接口失败记录和本版联测范围';
      flag = true;
    } else if (pending) {
      next = scopeNotice(pending) || deliveryNotice(pending) || designFailure(pending) || titleChoice(pending) || tasks[pending.lifecycle_status] || tasks[pending.status];
      flag = true;
    } else if (item.status === 'blocked') {
      next = '检查任务暂停原因';
      flag = true;
    } else if (active.length || apiState === 'running' || item.status === 'running') next = '查看执行进度';
    else if (apiGap && gaps.length === 1) next = '核对本版接口范围和联测记录';
    else if (gaps.length) next = gaps.some(g => g.state === 'conflict') ? '核对本版安装包' : '核对缺少的测试证据';
    else if (design?.lifecycle_status === 'awaiting_qa_build') next = '等待 QA 测试包';
    else if (design?.full_lifecycle && design.status !== 'qa_completed') next = '查看自动跟进进度';
    else if (action) next = action.phase === 'review' ? '评审已有用例' : '处理' + action.label;
    else if (item.commands?.qa_report?.status === 'qa_report_ready') next = '核对报告，待回写飞书';
    else if (item.status === 'done') next = '核对本版测试结果';
    else if (item.steps?.find(s => s.mine && s.status !== 'done')?.phase === 'smoke') next = '等待测试冒烟节点开启，核对对应安装包';
    else next = '等待飞书节点开启';
    return {current,results,issue,gaps,api,apiState,apiMissing,apiGap,independentFailure,active:active[0],flag:flag || apiGap,next,pending};
  }
  function summary(item, version, assessment, time) {
    const steps = (item.steps || []).filter(s => s.mine).map(s =>
      s.label + (s.status === 'done' ? '已完成' : s.status === 'todo' ? '待处理' : '未开始'));
    const report = item.commands?.qa_report;
    const lifecycle = item.commands?.design_cases;
    return [version.title + ' · ' + item.title, time && '工作台读取时间（北京时间）' + time,
      steps.length && '我的飞书节点 · ' + steps.join('，'),
      ...assessment.results.map(row => row.platform + ' · ' + row.entries.map(e =>
        e.label + ' ' + (e.state === 'failed' ? '批次失败' : e.text)).join('，')),
      assessment.apiMissing ? '接口 · 未见本版联测记录' : assessment.apiState &&
        ['接口', states[assessment.apiState], assessment.apiState === 'not_applicable' && assessment.api.reason].filter(Boolean).join(' · '),
      'QA 报告 · ' + (report?.status === 'qa_completed' || (lifecycle?.full_lifecycle && lifecycle.status === 'qa_completed') ? '已回写飞书' :
        report?.status === 'qa_report_ready' ? '已生成，尚未确认回写' : '未确认回写'),
      '下一步 · ' + assessment.next, storyLink(item,version)].filter(Boolean).join('\n');
  }
  // A read-only, personal checklist. It can never submit or approve a release.
  const reviewLabels = {issue:'异常',gap:'待核对',active:'执行中',waiting:'等前置',recorded:'已有执行证据'};
  function releaseReview(version, includeApi = false) {
    const named = row => row && typeof row.id === 'string' && id.test(row.id) &&
      typeof row.title === 'string' && row.title.trim().length > 0;
    if (!named(version) || typeof version.readAt !== 'string' || !version.readAt.trim() ||
        !Array.isArray(version.requirements) || !version.requirements.length) return null;
    const ids = new Set();
    const rows = [];
    const order = Object.keys(reviewLabels);
    const counts = Object.fromEntries(order.map(k => [k,0]));
    for (const item of version.requirements) {
      if (!named(item) || ids.has(item.id) ||
          (item.runs != null && (!Array.isArray(item.runs) || item.runs.some(run => !run || typeof run !== 'object'))) ||
          (item.required_platforms != null && !Array.isArray(item.required_platforms)) ||
          (item.commands && Object.values(item.commands).some(c => !c || typeof c !== 'object')) ||
          (includeApi && item.commands?.run_api_tests?.api_cases?.some?.(c => !c || typeof c !== 'object')) ||
          !Array.isArray(item.steps) || item.steps.some(s => !s) || !item.steps.some(s => s.mine === true)) return null;
      ids.add(item.id);
      const review = assessment(item,version,includeApi);
      const required = item.required_platforms;
      const notes = [], used = new Set();
      const {independentFailure} = review;
      if (independentFailure) notes.push('独立接口 失败（仅供参考）');
      const problem = Boolean(review.issue || independentFailure || ['failed','blocked'].includes(review.apiState));
      const running = Boolean(review.active || review.apiState === 'running' || item.status === 'running');
      let gap = false;
      const missing = label => { gap = true; notes.push(label); };
      if (!Array.isArray(required) || !required.length || required.some(p => !Object.hasOwn(names,p))) {
        missing('测试端待确认');
      }
      if (!releaseNumber(version.title)) missing('版本号待确认');
      const started = Boolean(review.current.length || item.status === 'done' || item.commands?.qa_report ||
        item.commands?.design_cases?.status === 'qa_completed' || item.steps.some(s =>
          ['smoke','qa'].includes(s.phase) && s.status === 'done'));
      for (const row of review.results) {
        for (const {state, label, batch, text} of row.entries) {
          const prefix = row.platform + ' ' + label;
          if (batch?.id && used.has(batch.id)) {
            missing(prefix + ' 批次重复');
            continue;
          }
          if (batch?.id) used.add(batch.id);
          if (state === 'passed') {
            if (batch.settled !== true || batch.archived !== true || batch.report_status !== 'ready') missing(prefix + ' 归档待确认');
            continue;
          }
          if (state === 'missing' && (!started || !required?.includes(row.key))) continue;
          if (attention.has(state) || ['running','queued'].includes(state)) notes.push(prefix + ' ' + text);
          else missing(prefix + ' ' + text);
        }
      }
      if (review.apiMissing && !review.apiState && started) missing('接口 未见本版联测记录');
      if (review.apiState && review.apiState !== 'passed') {
        notes.push(review.apiMissing ? '接口 未见本版联测记录' : '接口 ' + states[review.apiState]);
        if (review.apiState === 'unverified') gap = true;
      }
      if (review.flag && !problem) missing(review.next);
      const receipt = item.commands?.qa_report || (item.commands?.design_cases?.full_lifecycle && item.commands.design_cases);
      const report = receipt?.status === 'qa_completed' ? '已回写飞书' :
        receipt?.status === 'qa_report_ready' ? '已生成，待确认回写' : '未确认回写';
      const kind = problem ? 'issue' : gap ? 'gap' : running ? 'active' : !started ? 'waiting' : 'recorded';
      const action = kind === 'recorded' ? '核对 QA 报告和缺陷进度' :
        kind === 'gap' && !review.flag && !review.gaps.length ? '核对测试范围与原批次' : review.next;
      counts[kind]++;
      rows.push({id:item.id,title:item.title,kind,label:reviewLabels[kind],report,action,
        detail:notes.join('，'),link:storyLink(item,version)});
    }
    rows.sort((a,b) => order.indexOf(a.kind) - order.indexOf(b.kind));
    const scope = '仅含我负责的 ' + rows.length + ' 条需求，整版结论请看版本报告。';
    const totals = order.filter(k => counts[k]).map(k => reviewLabels[k] + ' ' + counts[k]).join(' · ');
    const summary = [version.title + ' · 发布前核对', scope, '读取时间（北京时间）' + version.readAt, totals,
      ...rows.flatMap(r => ['【'+r.label+'】'+r.title, r.detail, 'QA 报告 · '+r.report,
        r.detail.includes(r.action) ? '' : '下一步 · '+r.action,r.link].filter(Boolean))].join('\n');
    return {counts,rows,scope,totals,summary};
  }
  const designStages = {
    reading:'正在读取飞书需求', materials:'正在核对需求材料', generating:'正在生成用例',
    checking:'正在检查覆盖情况', repairing:'正在补写遗漏场景', rechecking:'正在复核补写结果',
    syncing:'正在同步 AgileTC 和设计链接', writing:'正在核对飞书设计节点'
  };
  function designProgress(result) {
    const state = result.design_progress;
    if (!state) return '';
    const elapsed = Math.max(0, Number(state.elapsed) || 0);
    const duration = elapsed >= 60 ? Math.floor(elapsed / 60) + ' 分 ' + elapsed % 60 + ' 秒' : elapsed + ' 秒';
    if (state.stage === 'queued') {
      return [result.status === 'prd_only_sync_queued' ? '同步已排队' : '用例任务已排队',
        state.ahead ? '前面约有 ' + state.ahead + ' 个待处理设计任务' : '等待后台接单', '已等 ' + duration].join(' · ');
    }
    return [designStages[state.stage] || '正在处理用例', '已用 ' + duration,
      state.calls ? '已发起 ' + state.calls + ' 次模型请求' : '',
      state.idle >= 180 ? '最近 ' + Math.floor(state.idle/60) + ' 分钟没有新进展，正在等待回执' : ''].filter(Boolean).join(' · ');
  }
  function designPending(result) {
    if (result.design_gap_revision) return false;
    return !!result.design_progress || ['queued','design_running','design_busy','prd_design_rechecking',
      'prd_only_sync_queued','agiletc_creation_pending','design_node_pending'].includes(result.status);
  }
  function designQuery(raw) {
    const text = raw.trim();
    const link = text.match(/https:\/\/project\.feishu\.cn\/[^\s，。]+/g);
    if (link?.length === 1 && story.test(link[0])) return link[0].split(/[?#]/)[0];
    if (!/(?:生成|编写|设计)(?:这条需求的)?(?:测试)?用例/.test(text)) return text;
    return text.replace(/^(?:请)?(?:帮我|给我)?(?:生成|编写|设计)(?:这条需求的)?(?:测试)?用例[：:\s]*/, '')
      .replace(/(?:的)?(?:生成|编写|设计)(?:测试)?用例$/, '').replace(/^(?:请)?(?:帮我)?(?:为|给)/,'').trim();
  }
  function gapAction(parent, result, request, onReply) {
    const stats = result.design_sync_coverage;
    const audit = result.manual_audit;
    const partial = !!audit && !stats && result.design?.reason === 'prd_audit_incomplete' &&
      result.design.status === 'design_failed' && Number.isSafeInteger(result.case_count) && result.case_count > 0;
    if (result.status !== 'prd_design_coverage_pending' || result.review_gaps?.some(g => g?.code === 'confirmed_rule_conflict') ||
        !/^[a-f0-9]{64}$/.test(result.design_gap_revision || '') || !/^[a-f0-9]{64}$/.test(result.id || '') ||
        (!partial && (stats?.met !== false || !Array.isArray(stats.missing) || !stats.missing.length)) ||
        result.agiletc_url || result.preview || result.design_progress || result.design_gap_approval) return;
    const add = (host, tag, text) => {
      const el = host.ownerDocument.createElement(tag);
      el.textContent = text;
      if (tag === 'button') el.type = 'button';
      host.append(el);
      return el;
    };
    const panel = add(parent, 'section', '');
    panel.className = 'wi-sync';
    panel.setAttribute('aria-label','手动同步用例');
    const body = add(panel,'div','');
    add(body,'strong',[result.case_count + ' 条用例', partial ? '原文复核未完成' :
      '已覆盖 ' + stats.covered + ' / ' + stats.total + ' 项规则'].join(' · '));
    if (partial) {
      add(body,'p',['暂无正式覆盖率', audit.pending && audit.pending + ' 处原文待核对',
        audit.disputed && audit.disputed + ' 条用例有异议'].filter(Boolean).join(' · '));
    } else {
      if (audit) add(body,'p',audit.disputed ? audit.disputed+' 条用例有异议，请核对审核依据。' : '还有待复核内容，请核对审核依据。');
      const detail=add(body,'details','');
      add(detail,'summary','查看 '+stats.missing.length+' 项未覆盖规则');
      const list=add(detail,'ul','');
      for (const key of stats.missing) add(list,'li',[key,result.uncovered_labels?.[key]].filter(Boolean).join(' · '));
    }
    add(body,'p','点击即接受本版未核实项，回填用例链接并完成飞书设计。保留审核记录，不推进评审或测试。');
    const save = add(panel,'button','同步到 AgileTC 和飞书');
    const feedback = add(body,'p','');
    feedback.setAttribute('role','status');
    save.onclick = async () => {
      if (save.disabled || !save.isConnected) return;
      save.disabled = true;
      feedback.textContent = '正在提交这版用例…';
      try {
        const reply = await request('/platform/requirement-design/command/confirm-design-gaps', {
          method:'POST', body:{id:result.id,revision:result.design_gap_revision,accept_uncovered:true}
        });
        if (reply.id !== result.id || reply.design_gap_approval?.revision !== result.design_gap_revision) throw new Error();
        if (save.isConnected) onReply(reply);
      } catch (error) {
        feedback.textContent = error.message || '提交结果待确认，请刷新原任务核对。';
      }
    };
  }
  return {titleChoice,syncChoice,deliveryNotice,designStages,designProgress,designPending,gapAction,designQuery,apiSpecific,scopeNotice,scopeReason,designReason,designFailure,validCaseUrl,designRecovery,designNotes,designSections,apiDesignLink,checkedJoint,jointRun,releaseReview,checkedBatch,apiStatus,apiLabel,parse,resolve,storyLink,assessment,summary,releaseNumber,buildScope,states,names};
})();
