"""Interpret an operator command without letting the model authorize execution."""
import re
import unicodedata

INTENTS = {"run_tests", "design_cases", "regress_build", "qa_report", "check_progress", "run_api_tests"}
BUILD_NUMBER = r"(?:Build|构建编号|构建号)\s*[:：#]?\s*([1-9][0-9]{0,17})"
BUILD_ID = r"om_[A-Za-z0-9]{8,120}"
PLATFORMS = {"android": "android", "安卓": "android", "ios": "ios", "苹果": "ios"}
PROMPT = (
    '从用户原文提取动作和需求标题或飞书链接。输出 JSON。普通需求测试、UI 和 API 一起测、同步测接口用 run_tests，'
    '生成用例用 design_cases，返回 intent 和 requirement。'
    '单独进行接口测试时用 run_api_tests，仅返回 intent 和 requirement。'
    '接口测试可以先于 UI 和打包。此时不得选 design_cases 或 run_tests。'
    '指定明确 Build 编号或飞书消息 ID 回归时用 regress_build，返回 intent、requirement、build、platform、defect。'
    '查看需求测试进度、卡点或下一步时用 check_progress，仅返回 intent 和 requirement。'
    '要求汇总测试环境结果或出测试报告用 qa_report，返回 intent 和 requirement。'
    'build 原样截取完整的 Build 123、构建号 123 或 om_ 消息 ID。platform 和 defect 无明确原文时留空。'
    'requirement 只截取需求名称或链接，去掉前面的“回归”等动作词。'
    '仅在用户明确要求关单时提取缺陷编号，用纯数字字符串；不能推断。无法确定用 unknown。'
    '禁止自行决定项目节点、构建、缺陷状态、权限或工具调用。'
)

def _parse_with_qwen(command):
    from task_server.config import dashscope_text_model
    from .ai_skill_service import load_ai_skill_prompt

    from .requirement_design_model import _call

    skill = load_ai_skill_prompt("workbench_command")
    content = [{"type": "text", "text": command}]
    parsed, _, _ = _call(dashscope_text_model(), content, system_prompt=PROMPT + "\n" + skill)
    return parsed


def _title_key(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def parse_command(command, *, model=_parse_with_qwen):
    if not isinstance(command, str) or not 1 <= len(command.strip()) <= 1000:
        raise ValueError("invalid_command")
    draft = model(command.strip())
    if not isinstance(draft, dict) or not {"intent", "requirement"} <= set(draft):
        raise ValueError("invalid_command_result")
    intent = draft["intent"]
    requirement = draft["requirement"]
    if not isinstance(intent, str) or intent not in INTENTS:
        raise ValueError("unclear_intent")
    # Restore only a complete literal title from the standard workbench template.
    literal = re.fullmatch(r"帮我测一下\s*(.+)", command.strip())
    if (intent == "run_tests" and literal and isinstance(requirement, str)
            and _title_key(requirement) == _title_key(literal[1])):
        requirement = literal[1]
    if not isinstance(requirement, str) or not requirement.strip() or requirement.strip() not in command:
        raise ValueError("unclear_requirement")
    explicit_builds = {(int(match[1]), None) for match in re.finditer(BUILD_NUMBER, command, re.I)}
    explicit_builds.update((None, value.group()) for value in re.finditer(BUILD_ID, command))
    query_only = re.search(r"只(?:看|查|查询|想看|想查)[^，。；]{0,10}(?:阶段|状态|进度|进展)|不要(?:开始|执行|开跑|出报告|生成报告)", command)
    if query_only and intent != "check_progress":
        raise ValueError("progress_query_required")
    # A mixed request must never turn into debug-only API execution. The model
    # cannot enlarge an API-only request into a device or workflow operation.
    has_api = re.search(r"接口|API", command, re.I)
    mobile = r"(?:UI|界面|真机|手机|移动端|安卓|Android|iOS)"
    together = has_api and (re.search(mobile, command, re.I) or re.search(
        r"(?:测|跑|回归|验证).{0,80}(?:同步|同时|一起|一并|顺便|以及|另外|也(?:要|测|跑)).{0,25}(?:接口|API)|"
        r"(?:需求|功能).{0,20}(?:接口|API).{0,8}(?:联测|一起|同步|同时)", command, re.I))
    api_only = has_api and not together
    if api_only and intent not in {"run_api_tests", "check_progress", "qa_report"} and re.search(
            r"(?:测|跑|执行)[^，。；]{0,48}(?:接口|API)|(?:接口|API)\s*(?:测试|回归)", command, re.I):
        raise ValueError("api_test_intent_required")
    if intent in {"run_tests", "regress_build", "run_api_tests"} and (re.search(
            r"(?:不要|不测|不跑|不执行|别|跳过|无需|不用|禁止)[^，。；]{0,12}(?:UI|真机|手机|接口|API)|"
            r"(?:接口|API|UI|真机)\s*(?:先)?(?:别|不测|不跑|跳过|不用|不要)", command, re.I) or
            (intent != "run_api_tests" and re.search(r"(?:仅|只)(?:测|跑|执行|验证)\s*" + mobile, command, re.I))):
        raise ValueError("test_scope_confirmation_required")
    if intent == "run_api_tests":
        if (not api_only or not re.search(r"测|跑|回归|执行|验证", command) or set(draft) != {"intent", "requirement"} or explicit_builds
                or re.search(r"正式环境|生产环境|线上环境|只生成|仅生成|不要执行|不用执行", command)):
            raise ValueError("invalid_api_test_command")
        return intent, requirement.strip(), None
    if intent == "check_progress":
        if set(draft) != {"intent", "requirement"} or explicit_builds:
            raise ValueError("invalid_progress_query")
        return intent, requirement.strip(), None
    close = re.search(r"关闭\s*(?:原|飞书|原飞书)?\s*(?:缺陷|bug)|关单", command, re.I)
    if re.search(r"(?:不(?:要|用|必|需)?|无需|别|禁止)[^，。；]{0,12}(?:关闭|关单)", command):
        close = None
    reporting = re.search(r"出\s*(?:一份\s*)?(?:(?:QA|测试环境|测试)\s*)?报告|生成[^，。；]{0,12}报告|汇总[^，。；]{0,12}(?:结果|报告)", command, re.I)
    if intent == "qa_report":
        if set(draft) != {"intent", "requirement"} or not reporting or explicit_builds or close:
            raise ValueError("invalid_qa_report_command")
        finish = re.search(
            r"(?:QA|测试环境)\s*(?:测试|验证)\s*(?:已(?:经)?|都)?(?:结束|完成)(?:了)?(?=[，。；！!\s]|$)"
            r"|(?:标记|完成|关闭)\s*(?:飞书\s*)?(?:QA|测试环境)(?:测试环境)?(?:验证)?节点", command, re.I)
        report_only = re.search(r"[？?]|如果|假如|例如|比如|是否|(?:结束|完成)(?:了)?\s*(?:后|再)|(?:不要|不用|无需|只出|仅出|还没|尚未|未完成|别|禁止)[^，。；]{0,18}(?:节点|标记|完成|报告|更新|回写)|报告(?:即可|就行)", command)
        return intent, requirement.strip(), {"finish_qa": bool(finish and not report_only)}
    if reporting and intent == "run_tests":
        raise ValueError("invalid_qa_report_command")
    if intent != "regress_build":
        if set(draft) != {"intent", "requirement"}:
            raise ValueError("invalid_command_result")
        if intent == "run_tests" and (explicit_builds or close):
            raise ValueError("specified_build_required")
        return intent, requirement.strip(), None
    if set(draft) != {"intent", "requirement", "build", "platform", "defect"}:
        raise ValueError("invalid_command_result")
    build, platform, issue = (draft[key] for key in ("build", "platform", "defect"))
    if not all(isinstance(value, str) for value in (build, platform)) or type(issue) not in (str, int):
        raise ValueError("invalid_command_result")
    issue = str(issue).lstrip("#＃").strip()
    requirement = requirement.strip()
    sequence = re.fullmatch(BUILD_NUMBER, build, re.I)
    if not build or build not in command or not (sequence or re.fullmatch(BUILD_ID, build)):
        raise ValueError("invalid_requested_build")
    selected = (int(sequence[1]), None) if sequence else (None, build)
    if explicit_builds != {selected}:
        raise ValueError("ambiguous_requested_build")
    selection = {"sequence": selected[0]} if sequence else {"id": selected[1]}
    if platform:
        if platform.lower() not in command.lower() or platform.lower() not in PLATFORMS:
            raise ValueError("invalid_requested_platform")
        selection["platform"] = PLATFORMS[platform.lower()]
    if close or issue:
        if (not close or not re.fullmatch(r"[1-9][0-9]{0,17}", issue)
                or not re.search(r"(?:缺陷|Bug|单号)\s*[#:：]?\s*" + issue + r"(?![0-9])", command, re.I)):
            raise ValueError("explicit_defect_required")
        selection["issue"] = int(issue)
    if requirement.startswith("回归") and re.search(re.escape(build) + r"\s*" + re.escape(requirement), command):
        requirement = requirement.removeprefix("回归").lstrip()
        if not requirement:
            raise ValueError("unclear_requirement")
    return intent, requirement, selection


def interpret(command, *, model=_parse_with_qwen):
    intent, requirement, _ = parse_command(command, model=model)
    return intent, requirement


def _node_schedule_summary(node):
    schedules = node.get("schedules")
    if not isinstance(schedules, list) or not all(isinstance(row, dict) for row in schedules):
        return {"schedule_verified": False}
    missing = []
    if not schedules or any(not row.get("estimate_start_date") or not row.get("estimate_end_date") for row in schedules):
        missing.append("schedule")
    if not schedules or any(not row.get("points") for row in schedules):
        missing.append("estimate")
    return {"schedule_verified": True, "missing_fields": missing}


def qa_verification_active(item):
    return any(re.sub(r"\s+", "", str(node.get("name", ""))).lower() in
               {"qa测试环境验证", "测试环境验证"}
               for node in item.get("current_nodes", []) if isinstance(node, dict))


def next_action(intent, live_stage):
    if live_stage in {"unknown", None}:
        return "stage_unverified"
    if intent == "design_cases" and live_stage in {"development", "smoke", "qa"}:
        return "prepare_cases"
    if intent == "run_tests":
        if live_stage == "development":
            return "not_handed_off"
        if live_stage == "smoke":
            return "prepare_and_run"
    return "stage_ineligible"


def inspect_requirement(command, configs, *, post, policies=None, model=_parse_with_qwen):
    """Resolve the command against the project's configured scope and live workflow."""
    intent, requirement, selection = parse_command(command, model=model)
    linked_id = re.fullmatch(r"https://project\.feishu\.cn/[A-Za-z0-9_-]+/story/detail/([0-9]+)", requirement)
    policies = policies or {}
    groups = {}
    for config in configs:
        key = config["project_key"], config["work_item_type_key"]
        groups.setdefault(key, []).append(config)
    candidates = {}
    title_only = set()
    for (project, item_type), rules in groups.items():
        base = f"/open_api/{project}/work_item/{item_type}"
        configured = policies.get(project, {})
        pinned_ids = {
            int(item) for item, policy in configured.items()
            if re.fullmatch(r"[0-9]{1,20}", item) and
            (item == linked_id[1] if linked_id else any(requirement in alias for alias in policy.get("aliases", [])))
        }
        scoped_ids = set(pinned_ids)
        exact_ids = set()
        for rule in (() if pinned_ids else rules):
            for page in range(1, 101):
                rows = post(base + "/search/params", {
                    "search_group": rule["search_group"], "fields": ["name"],
                    "page_num": page, "page_size": 50,
                }).get("data")
                if not isinstance(rows, list) or len(rows) > 50:
                    raise ValueError("飞书需求列表暂不可用")
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    title = row.get("name") or ""
                    item_id = str(row.get("id"))
                    if (item_id.isascii() and item_id.isdigit() and
                            (item_id == linked_id[1] if linked_id else requirement in title) and
                            (not rule.get("title_contains") or rule["title_contains"] in title)):
                        scoped_ids.add(int(item_id))
                    elif (intent == "run_tests" and item_type == "story"
                          and item_id.isascii() and item_id.isdigit() and isinstance(title, str)
                          and (item_id == linked_id[1] if linked_id else _title_key(requirement) == _title_key(title))):
                        # Discovery only. A title match cannot grant the right to run a job.
                        exact_ids.add(int(item_id))
                if len(rows) < 50:
                    break
            else:
                raise ValueError("需求范围太大，请缩小范围")
        if intent == "run_tests" and item_type == "story" and not (scoped_ids or exact_ids):
            from .requirement_auto_smoke import known_design_ids
            exact_ids.update(known_design_ids(rules, requirement, linked_id[1] if linked_id else None))
        title_only.update((project, str(i)) for i in exact_ids - scoped_ids)
        scoped_ids.update(exact_ids)
        if not scoped_ids:
            continue
        if len(scoped_ids) > 50:
            return {"status": "ambiguous_requirement", "intent": intent}
        fields = ["name", "current_nodes"]
        if intent in {"check_progress", "qa_report", "run_api_tests", "run_tests", "regress_build"}:
            fields.append("planning_version")
        if intent == "check_progress":
            for item_id in scoped_ids:
                fields.extend(configured.get(str(item_id), {}).get("case_link_fields", ()))
        details = post(base + "/query", {
            "work_item_ids": sorted(scoped_ids), "fields": list(dict.fromkeys(fields)),
            "expand": {"need_workflow": True},
        }).get("data")
        if not isinstance(details, list):
            raise ValueError("飞书节点暂不可用")
        for row in details:
            if (isinstance(row, dict) and str(row.get("id")) in {str(i) for i in scoped_ids}
                    and row.get("project_key") == project and row.get("work_item_type_key") == item_type):
                if (not linked_id and (project, str(row["id"])) in title_only
                        and _title_key(row.get("name") or "") != _title_key(requirement)):
                    return {"status": "requirement_not_found", "intent": intent}
                candidates[project, row["id"]] = row, rules
    if len(candidates) != 1:
        return {"status": "ambiguous_requirement" if candidates else "requirement_not_found", "intent": intent}
    row, rules = next(iter(candidates.values()))
    nodes = row.get("current_nodes") or []
    active = {node["id"] for node in nodes if isinstance(node, dict) and isinstance(node.get("id"), str)}
    stages = {
        {"development_design": "development", "qa_build_smoke": "smoke", "ready_smoke": "smoke"}.get(rule.get("mode"))
        for rule in rules if active.intersection(rule.get("current_node_ids", []))
    }
    policy = policies.get(row["project_key"], {}).get(str(row["id"]), {})
    smoke_node = policy.get("smoke_node_id")
    design_node = policy.get("design_node_id")
    if smoke_node in active:
        stage = "smoke"
    elif design_node in active or any(node.get("name") == "测试用例评审" for node in nodes if isinstance(node, dict)):
        stage = "development"
    else:
        stage = next(iter(stages)) if len(stages) == 1 else "unknown"
    workflow = row.get("workflow_infos") or {}
    smoke_done = bool(smoke_node and any(
        node.get("id") == smoke_node and node.get("actual_finish_time")
        for node in (workflow.get("workflow_nodes") or [])))
    if intent == "regress_build" and smoke_done and qa_verification_active(row):
        stage = "qa"
    status = next_action(intent, stage)
    pilot = policy.get("prd_first") or {}
    if intent == "design_cases" and active.intersection(pilot.get("allowed_nodes", ())):
        status = "prepare_cases"
    if intent == "run_api_tests":
        from .requirement_qa_report import planning_version
        version = planning_version(row)
        if policy.get("api_test") and version:
            status, selection = "prepare_api_tests", {"planning_version_id": version}
        else:
            status = "api_scope_unconfigured"
    if intent == "qa_report":
        from .requirement_qa_report import ACTION, planning_version
        version = planning_version(row)
        if version:
            selection = dict(selection, planning_version_id=version)
        status = ACTION if version else "qa_version_unverified"
    if intent == "regress_build" and stage in {"smoke", "qa"}:
        status = "prepare_specified_build"
    reason = None
    if intent == "run_tests" and smoke_done and smoke_node not in active:
        status = "smoke_already_completed"
    elif intent == "run_tests" and qa_verification_active(row):
        status = "stage_ineligible"
        reason = "需求已进入 QA 验证，可在发包验收查看关联构建与报告。"
    elif intent == "run_tests" and policy and not smoke_done and smoke_node not in active and active:
        status = "not_handed_off"
    if intent == "run_tests" and status == "prepare_and_run":
        if not policy:
            status = "command_story_policy_unconfigured"
        elif (row["project_key"], str(row["id"])) in title_only:
            status = "command_title_outside_execution_scope"
    if status in {"prepare_and_run", "prepare_specified_build"}:
        from .requirement_qa_report import planning_version
        version = planning_version(row)
        if not version:
            status = "qa_version_unverified"
        else:
            selection = dict(selection or {}, planning_version_id=version)
    result = {
        "status": status, "intent": intent, "requirement_id": row["id"],
        "title": row["name"], "nodes": [node.get("name") for node in nodes if isinstance(node, dict)],
        "project": row["project_key"], "app_id": rules[0].get("app_id"),
        **({"selection": selection} if selection else {}),
        **({"reason": reason} if reason else {}),
    }

    if (intent == "run_tests" and result["app_id"] == "com.kfb.model"
            and (linked_id or _title_key(requirement) == _title_key(row["name"]))
            and not re.search(r"接口|API", command, re.I)
            and len({r.get("app_id") for r in rules}) == 1):
        from .requirement_qa_report import planning_version
        allowed = [r for r in rules if r.get("mode") == "qa_build_smoke"
                   and r.get("work_item_type_key") == "story"]
        nodes = [n for n in workflow.get("workflow_nodes") or [] if isinstance(n, dict) and n.get("name") == "测试冒烟"]
        if len(allowed) == len(nodes) == 1 and nodes[0].get("id") in allowed[0].get("current_node_ids", []):
            node = nodes[0]
            done = bool(node.get("actual_finish_time")) and node["id"] not in active
            if (not policy and (done or status == "command_story_policy_unconfigured")) or (
                    done and smoke_node == node["id"] and status == "smoke_already_completed"):
                version = planning_version(row)
                if not version:
                    return dict(result, status="qa_version_unverified")
                result.pop("reason", None)
                result.update(status="auto_smoke_match", selection=dict(planning_version_id=version,
                              auto_smoke_node=node["id"], completed_smoke=done))

    if intent == "check_progress":
        from .feishu_requirement_sync import _value
        from .my_test_versions import AGILETC, QA_NODES, _link
        from .requirement_qa_report import planning_version

        phase_names = {**QA_NODES, "产品发布前体验": "pre_release"}
        active_phases = {phase_names.get("".join(str(node.get("name", "")).lower().split()))
                         for node in nodes if isinstance(node, dict)}
        phase = next((name for name in ("production", "pre_release", "qa", "smoke") if name in active_phases), stage)
        milestones = []
        for node in (workflow.get("workflow_nodes") or nodes):
            if not isinstance(node, dict):
                continue
            name = node.get("name") or ""
            step = phase_names.get("".join(name.lower().split()))
            if step:
                state = "active" if node.get("id") in active else "done" if node.get("actual_finish_time") else "waiting"
                milestone = dict(label=name, kind=step, status=state)
                if state == "active":
                    milestone.update(_node_schedule_summary(node))
                milestones.append(milestone)
        case_urls = set()
        for key in policy.get("case_link_fields", ()):
            value = _value(row.get("fields") or [], key)
            url = value.get("link") if isinstance(value, dict) else value
            if isinstance(url, str) and AGILETC.fullmatch(url):
                case_urls.add(url)
        result.update(status="requirement_progress", progress=dict(stage=phase, version=planning_version(row),
            milestones=milestones, link=_link(row, row["work_item_type_key"], str(row["id"])),
            configured=bool(policy.get("required_platforms") and policy.get("case_link_fields")),
            case_url=case_urls.pop() if len(case_urls) == 1 else None))
    return result
