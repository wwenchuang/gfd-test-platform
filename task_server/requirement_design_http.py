"""Authenticated requirements and generated design evidence, separate from execution."""
from task_server.services import requirement_design as design
from task_server.services import requirement_evaluation_view as evaluation
from task_server.services.operation_attribution import current_actor
from task_server.services.ui_execution_contract import AccessDenied

BASE = '/api/platform/requirement-design'


def _actor(handler):
    actor=current_actor()
    owner, username=actor.get('user_id'),actor.get('username')
    if actor.get('kind') != 'user' or not owner or not design.authorized(owner,username):
        handler._json({'ok':False,'error':'需要 UI 查看、平台配置权限和完整应用范围'},403)
        return None
    return owner,username


def _serve(handler, operation, *, image=False, download=False, code=200, authorize=None):
    actor=(authorize or _actor)(handler)
    if not actor:
        return
    try:
        value=operation(*actor)
        if isinstance(value, dict) and any(key in value for key in ("joint_api", "lifecycle_execution", "qa_report", "_joint_reservation", "api_design")):
            from task_server.services.requirement_joint import display_for_actor
            value = display_for_actor(value, *actor)
    except AccessDenied:
        handler._json({'ok': False, 'error': '应用超出当前账号的查看范围'}, 403)
        return
    except design.Missing:
        handler._json({'ok':False,'error':'材料不存在或无权访问'},404)
        return
    except evaluation.Unavailable:
        handler._json({'ok': False, 'error': '评估材料暂时无法读取'}, 503)
        return
    except design.Busy:
        handler._json({'ok':False,'error':'已有生成任务在运行，请稍后查看记录'},429)
        return
    except ValueError as exc:
        handler._json({'ok':False,'error':str(exc)},400)
        return
    if image or download:
        mime, filename = 'image/png', None
        if download:
            mime, filename, value = value
        handler.send_response(200)
        handler._cors()
        handler.send_header('Content-Type', mime)
        if filename:
            handler.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        handler.send_header('Cache-Control','private, no-store')
        handler.send_header('X-Content-Type-Options','nosniff')
        handler.send_header('Content-Length',str(len(value)))
        handler.end_headers()
        handler.wfile.write(value)
    else:
        handler._json(dict(ok=True,**value),code)


def _params(args, expected, optional=()):
    if not isinstance(args,dict) or set(args)-set(optional)!=set(expected):
        raise ValueError('请求参数无效')


def register_routes(route_get,route_post):
    from task_server.practice_knowledge_http import register_routes as register_knowledge_routes
    register_knowledge_routes(route_get, route_post)
    from task_server import delivery_knowledge_http, visual_regression_http, web_acceptance_http
    for module in (delivery_knowledge_http, visual_regression_http, web_acceptance_http):
        module.register_routes(route_get, route_post)
    from task_server.platform_mcp_http import register_routes as register_mcp_routes
    register_mcp_routes(route_get, route_post)
    from task_server.requirement_intake_http import register_routes as register_intake_routes
    register_intake_routes(route_get, route_post)
    from task_server.requirement_collection_http import register_collection_routes
    register_collection_routes(route_get, route_post, _actor, _serve)
    from task_server.services import practice_result_view as practice

    from task_server.services import requirement_visual as visual
    visual_path = BASE + '/visual'

    @route_get(BASE + '/my-versions')
    def my_versions(handler, qs):
        from task_server.services import my_test_versions
        from task_server.services.feishu_project_client import ProjectUnavailable, ProjectRejected

        try:
            _params(qs, ())
            result = my_test_versions.read(current_actor())
        except AccessDenied:
            handler._json({'ok': False, 'error': '需要 UI 查看权限'}, 403)
            return
        except (ProjectUnavailable, ProjectRejected):
            handler._json({'ok': False, 'error': '飞书版本暂时无法读取'}, 503)
            return
        except ValueError:
            handler._json({'ok': False, 'error': '版本查询参数或数据有误'}, 400)
            return
        handler._json(dict(ok=True, **result), 200)

    @route_get(BASE + '/daily-check')
    def daily_check_status(handler, qs):
        def read(owner, username):
            from task_server.services.daily_case_design import manual_check
            _params(qs, ())
            return manual_check(owner, username)
        _serve(handler, read)

    @route_post(BASE + '/daily-check')
    def daily_check_start(handler, qs):
        def start(owner, username):
            from task_server.services.daily_case_design import manual_check
            _params(qs, ())
            _params(handler._body(), ())
            return manual_check(owner, username, start=True)
        _serve(handler, start, code=202)

    @route_post(BASE + '/command')
    def requirement_command(handler, qs):
        def inspect(owner, username):
            import json
            import os
            from pathlib import Path

            from task_server.services.feishu_project_client import project_post
            from task_server.services.feishu_requirement_sync import _config
            from task_server.services.requirement_agent_command import inspect_requirement
            from task_server.services import requirement_version_report, requirement_environment as environment

            body = handler._body()
            _params(body, ('command',), ('preview', 'version_case_design', 'full_lifecycle', 'lookup_design', 'version_choices', 'confirm_smoke', 'install_notice', 'test_note'))
            if 'test_note' in body:
                from task_server.services import requirement_test_notes as notes
                if set(body) - {'command','test_note','confirm_smoke','preview','install_notice',
                                'version_case_design','version_choices'}:
                    raise ValueError('test_note_scope')
                notes.clean(body['test_note'])
            if 'install_notice' in body and ('confirm_smoke' not in body
                    or not isinstance(body['install_notice'], str) or not body['install_notice']):
                raise ValueError('请先核对所选版本并确认安装')
            if 'confirm_smoke' in body and (set(body)-{'install_notice','test_note'} != {'command','confirm_smoke'}
                    or not isinstance(body['confirm_smoke'], str) or not body['confirm_smoke']):
                raise ValueError('请单独确认当前需求的冒烟')
            preview = body.get('preview', False)
            if type(preview) is not bool:
                raise ValueError('预览参数无效')
            full_lifecycle = body.get('full_lifecycle', False)
            if type(full_lifecycle) is not bool or ('full_lifecycle' in body and 'version_case_design' not in body):
                raise ValueError('请从版本需求卡片发起全流程')
            path = os.environ.get('MIDSCENE_FEISHU_REQUIREMENT_CONFIG')
            if not path:
                return {'status': 'project_not_configured'}
            try:
                configs = json.loads(Path(path).read_text(encoding='utf-8'))
                configs = configs if isinstance(configs, list) else [configs]
                configs = [cfg for cfg in configs if cfg.get('user_id') == owner]
                for cfg in configs:
                    _config(cfg)
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                return {'status': 'project_not_configured'}
            if not configs:
                return {'status': 'project_not_configured'}
            if 'version_choices' in body and ('version_case_design' not in body or
                    not isinstance(body['version_choices'], list) or full_lifecycle):
                raise ValueError('请从候选需求选择一个规划版本')
            if 'lookup_design' in body:
                if body['lookup_design'] is not True or set(body) != {'command','lookup_design'}:
                    raise ValueError('查找飞书需求不能同时提交任务')
                from task_server.services.requirement_version_case_design import lookup_design
                try:
                    return lookup_design(owner, configs, body['command'])
                except (RuntimeError, OSError):
                    return {'status':'feishu_unavailable','matches':[]}
            if 'version_case_design' in body:
                if preview:
                    raise ValueError('请从版本需求卡片提交用例设计')
                from task_server.services.requirement_version_case_design import start

                try:
                    return start(owner, configs, body['command'], body['version_case_design'],
                                 full_lifecycle=full_lifecycle,
                                 **({'test_note':body['test_note']} if 'test_note' in body else {}),
                                 **({'version_choices':body['version_choices']} if 'version_choices' in body else {}))
                except (RuntimeError, OSError):
                    return {'status': 'feishu_unavailable'}
            from task_server.services.requirement_command_jobs import COMMAND_ACTIONS, enqueue, preview_materials

            try:
                policy_path = os.environ.get('MIDSCENE_REQUIREMENT_COMMAND_POLICY')
                policies = json.loads(Path(policy_path).read_text()) if policy_path else {}
                reference = requirement_version_report.command_reference(
                    body['command'], requirement_types={cfg.get('work_item_type_key') for cfg in configs})
                if reference and 'confirm_smoke' in body:
                    return dict(status='stage_changed')
                if reference and 'test_note' in body:
                    raise ValueError('test_note_scope')
                if reference:
                    result = requirement_version_report.read(current_actor(), configs, policies, reference)
                    if not preview and result.get('version_report'):
                        result['report_document'] = requirement_version_report.word_export(result['version_report'])
                    return {**result, 'preview': preview}
                result = inspect_requirement(body['command'], configs, post=project_post, policies=policies)
            except (RuntimeError, OSError):
                return {'status': 'feishu_unavailable'}
            confirmation = body.get('confirm_smoke')
            if result.get('intent') in environment.EXECUTION_INTENTS and result.get('requirement_id'):
                problem = environment.qa_blocker(result, command=body['command'], note=body.get('test_note', ''))
                if problem:
                    return dict(problem, preview=preview, title=result['title'],
                                requirement_id=result['requirement_id'], intent=result['intent'])
                result['test_environment'] = 'qa'
            if confirmation is not None and (preview or result['status'] != 'auto_smoke_match'
                    or not result['selection']['completed_smoke'] or not isinstance(confirmation, str)):
                return dict(status='stage_changed')
            if 'test_note' in body and result.get('requirement_id'):
                if result.get('intent') not in ('run_tests','regress_build','run_api_tests','design_cases'):
                    raise ValueError('test_note_scope')
                result['test_plan'] = notes.build(owner, result, body['test_note'])
                if result['status'] == 'auto_smoke_match':
                    from task_server.services.reviewed_smoke_plan import digest
                    result['selection'] = dict(result['selection'], test_plan_revision=digest(result['test_plan']))
                elif (result['test_plan'].get('account_mask') and not preview and result['status'] in COMMAND_ACTIONS
                      and result['intent'] != 'design_cases'):
                    return dict(result,status='test_account_unverified')
            if result['status'] == 'auto_smoke_match':
                from task_server.services import requirement_auto_smoke as auto, requirement_command_jobs as jobs
                cfg = auto.matched_rule(configs, owner, result['project'], result['app_id'])
                done = result['selection']['completed_smoke']
                if done or preview:
                    try:
                        info = auto.check(cfg, str(result['requirement_id']), result, current_actor(),
                                          jobs._story, preview=True)
                    except (RuntimeError, OSError, ValueError, KeyError, TypeError, AttributeError):
                        return dict(status='auto_smoke_unverified')
                    if preview or not confirmation or info.get('status') != 'confirm_smoke_replay':
                        return {**result, **info, 'preview':preview}
                    if info['smoke_confirmation'] != confirmation:
                        return dict(status='stage_changed')
                    if 'install_notice' in body:
                        valid = [option for target in info.get('auto_targets', []) if target.get('can_install')
                                 for option in target.get('choices', []) if option['mid'] == body['install_notice']]
                        if len(valid) != 1:
                            return dict(status='stage_changed')
                        result['selection'] = dict(result['selection'], install_notice=body['install_notice'])
                    result['smoke_confirmation'] = confirmation
                    if info.get('replay_after'):
                        result['selection'] = dict(result['selection'], replay_after=info['replay_after'])
                return enqueue(owner, dict(result,status='prepare_and_run'))
            if result['status'] == 'requirement_progress':
                from task_server.services.requirement_progress import read

                rule = policies.get(result['project'], {}).get(str(result['requirement_id']), {})
                return {**result, 'progress': read(current_actor(), result, configs, rule,
                                                  preview_materials=preview_materials)}
            actionable = result['status'] in COMMAND_ACTIONS
            if actionable and not policy_path:
                result = {**result, 'status': 'command_workflow_unconfigured'}
                actionable = False
            rule = policies.get(result.get('project'), {}).get(str(result.get('requirement_id')), {})
            if preview:
                if result['status'] in ('prepare_specified_build', 'prepare_and_run'):
                    from task_server.services.requirement_joint import preview_scope
                    version = (result.get('selection') or {}).get('planning_version_id')
                    result['api_scope'] = preview_scope(rule, version)
                try:
                    materials = preview_materials(configs, result, rule) if actionable and rule and result.get('intent') != 'qa_report' else []
                except (RuntimeError, OSError):
                    return {**result, 'status': 'feishu_unavailable', 'preview': True}
                return {**result, 'preview': True, 'platforms': rule.get('required_platforms', []), 'materials': materials}
            design_flow = rule.get('prd_first') or {}
            return enqueue(owner, result, resume_synced_design=design_flow.get('finish_design_node') is True,
                           resume_completed_design=bool(design_flow.get('finish_review_node')),
                           resume_unsynced_description=rule.get('description_design') is True) if actionable else result
        _serve(handler, inspect)

    @route_get(BASE + '/design-tasks')
    def design_tasks(handler, qs):
        def recent(owner, username):
            from task_server.services.requirement_command_jobs import recent_design_tasks

            _params(qs, ())
            return dict(items=recent_design_tasks(owner))
        _serve(handler, recent)

    @route_get(BASE + '/audit-index')
    def audit_index(handler, qs):
        def index(owner, username):
            from task_server.services import requirement_command_jobs as jobs, requirement_design_review as review

            _params(qs, ('id', 'run'))
            receipt = jobs.read(owner, qs['id'])
            ref = receipt.get('design') or {}
            if (not qs['run'] or ref.get('design_id') != qs['run'] or not ref.get('source_id')
                    or receipt.get('status') == 'design_inputs_changed'):
                raise design.Missing()
            _, run = design.completed_design(owner, ref['source_id'], qs['run'])
            reviewed = review.apply_decisions(run['result'], qs['run'], receipt)
            return dict(id=qs['id'], run=qs['run'], items=review.rule_evidence(reviewed))
        _serve(handler, index)

    @route_get(BASE + '/command')
    def requirement_command_status(handler, qs):
        def status(owner, username):
            from task_server.services.requirement_api_workbench import command_view

            _params(qs, ('id',))
            receipt = command_view(owner, username, qs['id'])
            if receipt.get('status') == 'auto_smoke_submitted':
                from task_server.services.requirement_auto_smoke import current_results
                from task_server.services import nps_flow
                return nps_flow.decorate(owner, username, current_results(current_actor(), receipt))
            return receipt
        _serve(handler, status)

    @route_get(BASE + '/command/nps-flow')
    def nps_progress(handler, qs):
        def read(owner, username):
            from task_server.services import nps_flow
            _params(qs, ('id',))
            return dict(nps_flow=nps_flow.access(owner, username, qs['id']))
        _serve(handler, read)

    @route_post(BASE + '/command/nps-flow')
    def nps_record(handler, qs):
        def record(owner, username):
            from task_server.services import nps_flow
            _params(qs, ())
            if int(getattr(handler, 'headers', {}).get('Content-Length', 0)) > 65536:
                raise ValueError('回执超过大小限制')
            body = handler._body()
            _params(body, ('id', 'revision', 'action'), ('claim','evidence'))
            return dict(nps_flow=nps_flow.access(owner, username, body['id'], body))
        _serve(handler, record)

    @route_get(BASE + '/command/waiting')
    def waiting_commands(handler, qs):
        def waiting(owner, username):
            from task_server.services import requirement_command_jobs as jobs
            _params(qs, ())
            return jobs.waiting_commands(owner)
        _serve(handler, waiting)

    @route_post(BASE + '/command/pause')
    def pause_command(handler, qs):
        def update(owner, username):
            from task_server.services import requirement_command_jobs as jobs
            from task_server.services.requirement_api_workbench import command_view
            _params(qs, ())
            body = handler._body()
            _params(body, ('id', 'pause', 'revision'))
            jobs.set_paused(owner, body['id'], body['pause'], body['revision'])
            return command_view(owner, username, body['id'])
        _serve(handler, update)

    @route_get(BASE + '/command/feishu-status')
    def feishu_status(handler, qs):
        def check(owner, username):
            from task_server.services.requirement_version_case_design import read_feishu_status

            _params(qs, ('id',))
            return read_feishu_status(owner, username, qs['id'])
        _serve(handler, check)

    def correction(handler, qs, *, report=False, apply=False):
        def run(owner, username):
            from task_server.services import completed_design_repair
            _params(qs, ())
            data = handler._body()
            _params(data, ('id', 'confirmation') if apply else ('id',))
            if apply and not isinstance(data['confirmation'], str):
                raise ValueError('请重新核对原任务和预览')
            return completed_design_repair.handle(owner, username, data['id'], report=report,
                                                  confirmation=data.get('confirmation'))
        _serve(handler, run)

    @route_post(BASE + '/command/completed-design-preview')
    def completed_design_preview(handler, qs):
        correction(handler, qs)

    @route_post(BASE + '/command/completed-design-deliver')
    def completed_design_deliver(handler, qs):
        correction(handler, qs, apply=True)

    @route_post(BASE + '/command/report-correction-preview')
    def report_correction_preview(handler, qs):
        correction(handler, qs, report=True)

    @route_post(BASE + '/command/report-correction-apply')
    def report_correction_apply(handler, qs):
        correction(handler, qs, report=True, apply=True)

    @route_post(BASE + '/command/resume-design-only')
    def resume_requirement_design(handler, qs):
        def resume(owner, username):
            from task_server.services.requirement_command_jobs import resume_design_only

            _params(qs, ())
            body = handler._body()
            expected = ('id', 'version', 'versions', 'node')
            if 'prd_revision' in body or 'confirmed_notes' in body:
                expected += ('prd_revision', 'confirmed_notes')
                if not isinstance(body.get('confirmed_notes'), list) or not isinstance(body.get('prd_revision'), str):
                    raise ValueError('请重新核对需求文档和补充口径')
            _params(body, expected)
            return resume_design_only(owner, username, body['id'], body['version'], body['versions'], body['node'],
                                      prd_revision=body.get('prd_revision'), confirmed_notes=body.get('confirmed_notes'))
        _serve(handler, resume)

    @route_post(BASE + '/command/confirm-figma-section')
    def confirm_figma_section(handler, qs):
        def confirm(owner, username):
            from task_server.services.requirement_command_jobs import confirm_figma_section

            _params(qs, ())
            body = handler._body()
            _params(body, ('id', 'revision', 'section_revision', 'frames'))
            return confirm_figma_section(owner, body['id'], body['revision'], body['section_revision'], body['frames'])
        _serve(handler, confirm)

    def api_defect(handler, qs, *, submit=False, recheck=False):
        def resolve(owner, username):
            from task_server.services.requirement_api_workbench import ticket
            _params(qs, ())
            return ticket(current_actor(), handler._body(), submit=submit, recheck=recheck)
        _serve(handler, resolve)

    @route_post(BASE + '/command/api-defect-preview')
    def requirement_api_defect_preview(handler, qs):
        api_defect(handler, qs, submit=False)

    @route_post(BASE + '/command/api-defect-submit')
    def requirement_api_defect_submit(handler, qs):
        api_defect(handler, qs, submit=True)

    @route_post(BASE + '/command/api-defect-recheck')
    def requirement_api_defect_recheck(handler, qs):
        api_defect(handler, qs, recheck=True)

    def confirm_prd_action(handler, *, publish):
        def confirm(owner, username):
            from task_server.services.requirement_command_jobs import confirm_prd_only, confirm_prd_sync

            body = handler._body()
            _params(body, ('id', 'revision'), ('finish_review',) if publish else ())
            if not isinstance(body['id'], str) or len(body['id']) != 64:
                raise ValueError('任务编号无效')
            if publish:
                return confirm_prd_sync(owner, body['id'], body['revision'],
                                        finish_review=body.get('finish_review', False))
            return confirm_prd_only(owner, body['id'], body['revision'])
        _serve(handler, confirm)

    @route_post(BASE + '/command/check-design-gaps')
    def requirement_check_design_gaps(handler, qs):
        def submit(owner, username):
            from task_server.services.requirement_command_jobs import check_saved_gaps
            body = handler._body()
            _params(body, ('id','run'))
            if not all(isinstance(body[k],str) and body[k] for k in ('id','run')):
                raise ValueError('请选择原用例任务')
            return check_saved_gaps(owner, body['id'], body['run'])
        _serve(handler, submit)

    @route_post(BASE + '/command/confirm-design-gaps')
    def requirement_confirm_design_gaps(handler, qs):
        def submit(owner, username):
            from task_server.services.requirement_command_jobs import confirm_design_gaps
            body = handler._body()
            _params(body, ('id','revision','accept_uncovered'))
            if body.get('accept_uncovered') is not True or not isinstance(body['id'],str) or len(body['id'])!=64:
                raise ValueError('请先核对未覆盖项并确认仅同步设计')
            return confirm_design_gaps(owner, body['id'], body['revision'])
        _serve(handler, submit)

    @route_post(BASE + '/command/confirm-prd-only')
    def requirement_confirm_prd_only(handler, qs):
        confirm_prd_action(handler, publish=False)

    @route_post(BASE + '/command/confirm-prd-sync')
    def requirement_confirm_prd_sync(handler, qs):
        confirm_prd_action(handler, publish=True)

    @route_post(BASE + '/command/refresh-materials')
    def refresh_requirement_materials(handler, qs):
        def queue(owner, username):
            from task_server.services.requirement_command_jobs import queue_material_refresh

            body = handler._body()
            _params(body, ('id',), ('focus',))
            if not isinstance(body['id'], str) or len(body['id']) != 64:
                raise ValueError('任务编号无效')
            return queue_material_refresh(owner, body['id'], body.get('focus', ''))
        _serve(handler, queue)

    @route_post(BASE + '/command/coverage-review')
    def requirement_coverage_review(handler, qs):
        def save(owner, username):
            from task_server.services.requirement_command_jobs import save_coverage_review

            body = handler._body()
            _params(body, ('id', 'run', 'finding', 'clause', 'quote', 'note'))
            if not all(isinstance(value, str) for value in body.values()) or len(body['id']) != 64:
                raise ValueError('本次复核的任务或材料编号无效')
            return save_coverage_review(owner, body['id'], body['run'], body['finding'],
                                        body['clause'], body['quote'], body['note'])
        _serve(handler, save)

    @route_post(BASE + '/command/qa-report-details')
    def requirement_qa_report_details(handler, qs):
        def save(owner, username):
            from task_server.services.requirement_command_jobs import save_qa_report_details

            body = handler._body()
            _params(body, ('id', 'version', 'revision', 'details'))
            if not all(isinstance(body[key], str) for key in ('id', 'version', 'revision')):
                raise ValueError('报告或补录版本无效')
            return save_qa_report_details(owner, body['id'], body['version'], body['revision'], body['details'])
        _serve(handler, save)

    @route_get(visual_path + '/context')
    def visual_context(handler, qs):
        def read(owner, username):
            _params(qs, ('source',))
            with design._db() as db:
                _, source = design._source(db, owner, qs['source'])
            jobs = [dict(id=j['job_id'], name=j.get('target_task_name') or j.get('file'), device=j.get('device_id'),
                         time=j.get('started_at')) for j in visual.job_service.load_jobs(500)
                    if j.get('created_by') == username and j.get('report_url')]
            return dict(refs=source.get('figma_refs', []), jobs=jobs, history=visual.recent(owner, qs['source']))
        _serve(handler,read)

    @route_post(visual_path + '/boards')
    def visual_boards(handler, qs):
        def read(owner,username):
            body=handler._body()
            _params(body, ('link',))
            return visual.boards(body['link'])
        _serve(handler,read)

    @route_get(visual_path + '/steps')
    def visual_steps(handler, qs):
        def read(owner,username):
            _params(qs, ('job',))
            return dict(steps=visual.report_steps(visual.job_record(username,qs['job'])))
        _serve(handler,read)

    @route_get(visual_path + '/result')
    def visual_result(handler, qs):
        def read(owner,username):
            _params(qs, ('id',))
            return visual.result(owner,qs['id'],images=True)
        _serve(handler,read)

    @route_post(visual_path + '/investigate')
    def visual_investigate(handler, qs):
        def read(owner, username):
            body=handler._body()
            _params(body, ('id',))
            if not isinstance(body['id'],str) or len(body['id'])!=64:
                raise ValueError('对照报告编号无效')
            return visual.puzzle_investigation.investigate(owner,username,body['id'])
        _serve(handler,read)

    @route_post(visual_path + '/compare')
    def visual_compare(handler, qs):
        def create(owner,username):
            from task_server.background_jobs import acquire_heavy_workload_slot, release_heavy_workload_slot
            body=handler._body()
            _params(body,('source','link','version','board','job','step','environment'))
            if not all(isinstance(v,str) and 0<len(v)<=1000 for v in body.values()):
                raise ValueError('请选择需求、画板、执行记录和步骤')
            if not acquire_heavy_workload_slot('sync'):
                raise design.Busy()
            try:
                return visual.compare(owner,username,body)
            finally:
                release_heavy_workload_slot('sync')
        _serve(handler,create)

    def read_result(handler, qs, kind):
        def read(owner, username):
            _params(qs, ())
            return {'report': practice.report(kind, owner, username)}
        _serve(handler, read)

    def mobile_actor(handler):
        from task_server.services.ui_execution_contract import AccessDenied, require_ui_actor
        try:
            require_ui_actor(permission='ui.view', app_id='com.kfb.model')
        except AccessDenied:
            handler._json({'ok': False, 'error': '需要智小白3D的用例查看权限'}, 403)
            return None
        actor = current_actor()
        return actor['user_id'], actor['username']

    @route_get(BASE + '/evidence-report')
    def evidence_report(handler, qs):
        def read(owner, username):
            from task_server.services.completed_design_repair import evidence_report
            _params(qs, ('digest',))
            return evidence_report(qs['digest'])
        _serve(handler, read, authorize=mobile_actor)

    @route_get(BASE+'/practice-results/mobile')
    def mobile_result(handler, qs):
        def read(owner, username):
            _params(qs, ())
            return {'report': practice.mobile_observations()}
        _serve(handler, read, authorize=mobile_actor)

    @route_get(BASE+'/practice-results/mobile-frame')
    def mobile_result_frame(handler, qs):
        def read(owner, username):
            _params(qs, ('id',))
            return practice.mobile_frame(qs['id'])
        _serve(handler, read, image=True, authorize=mobile_actor)

    @route_get(BASE+'/practice-results/replay')
    def replay_result(handler, qs):
        read_result(handler, qs, 'replay')

    @route_get(BASE+'/practice-results/visual')
    def visual_result(handler, qs):
        read_result(handler, qs, 'visual')

    @route_get(BASE+'/practice-results/screenshot')
    def visual_screenshot(handler, qs):
        def read(owner, username):
            _params(qs, ('id',))
            return practice.screenshot(owner, username, qs['id'])
        _serve(handler, read, image=True)

    @route_get(BASE)
    def overview(handler,qs):
        def read(owner,username):
            _params(qs,(),('source_id',))
            return design.overview(owner,qs.get('source_id'))
        _serve(handler,read)

    def evaluation_result(handler, qs, *, blind=False):
        def read(owner, username):
            _params(qs, ())
            return evaluation.published(blind=blind)
        _serve(handler, read)

    @route_get(BASE+'/evaluation')
    def published_evaluation(handler, qs):
        evaluation_result(handler, qs)

    @route_get(BASE+'/evaluation/blind')
    def blind_handout(handler, qs):
        evaluation_result(handler, qs, blind=True)

    @route_get(BASE+'/standard-cases')
    def standard_cases(handler, qs):
        from task_server.services.requirement_standard_export import export
        def read(owner, username):
            _params(qs, ('source_id', 'run_id', 'format'))
            return export(owner, qs['source_id'], qs['run_id'], qs['format'])
        _serve(handler, read, download=True)

    @route_get(BASE+'/prototype')
    def prototype(handler,qs):
        def read(owner,username):
            _params(qs,('id','source_id'))
            return design.prototype(owner,qs['source_id'],qs['id'])
        _serve(handler,read,image=True)

    @route_post(BASE+'/page-loading-probe')
    def page_loading_probe(handler,qs):
        from .services.page_loading_probe import submit
        def run(owner,username):
            _params(qs,())
            body=handler._body()
            _params(body,('source_id','design_id','platform','operation_id'))
            if not all(isinstance(v,str) for v in body.values()):
                raise ValueError('请求参数无效')
            return {'batch':submit(**body)}
        _serve(handler,run)

    @route_post(BASE+'/installed-qa')
    def installed_qa(handler,qs):
        from .services.requirement_scripts import installed_qa as submit_trial
        def run(owner,username):
            _params(qs,())
            body=handler._body()
            _params(body,('source_id','design_id','platform','expected_version'))
            if (not all(isinstance(v,str) for v in body.values()) or body['platform'] not in ('android','ios')):
                raise ValueError('请选择需求设计及 QA 目标平台')
            return {'intake':submit_trial(owner,username,body['source_id'],body['design_id'],body['platform'],body['expected_version'])}
        _serve(handler,run)

    @route_post(BASE+'/source')
    def material(handler,qs):
        def upload(owner,username):
            _params(qs,())
            return {'source_id':design.import_source(owner,handler._body())}
        _serve(handler,upload,code=201)

    @route_post(BASE)
    def start(handler,qs):
        def generate(owner,username):
            _params(qs,())
            body=handler._body()
            _params(body,('source_id','request_id'))
            if not all(isinstance(v,str) for v in body.values()):
                raise ValueError('请求编号无效')
            return {'run':design.start(owner,username,body['source_id'],body['request_id'])}
        _serve(handler,generate,code=202)
