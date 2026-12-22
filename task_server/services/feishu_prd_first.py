"""Start an opted-in design with the PRD and resume it when its Figma frames are readable."""
import json
import re
from urllib.parse import urlsplit

from . import feishu_development_design as generation, feishu_project_client as project
from . import knowledge_service, requirement_coverage, requirement_design, requirement_intake
from . import workbench_design_materials as design_materials
from .agiletc_requirement_sync import _outline, merge_design, persisted_outline, sync_bound_case
from .feishu_requirement_sync import KEY, _item, _value
from .requirement_qa_report import planning_version

QUALITY_GAPS = {"design_incomplete", "scope_uncovered", "source_unused", "point_uncovered"}


def split_prd(clauses, headings):
    sections = []
    current = []
    for line in (line.strip() for clause in clauses for line in clause.splitlines()):
        if not line or re.fullmatch(r"[A-Za-z0-9._-]+[.](?:png|jpg|jpeg|webp)", line, re.I):
            continue
        if requirement_coverage.table_row(line):
            if current:
                sections.append("\n".join(current))
                current = []
            sections.append(line)
            continue
        starts_section = line in headings or any(heading.endswith("（") and line.startswith(heading) for heading in headings)
        if current and (starts_section or len("\n".join([*current, line])) > 900):
            sections.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        sections.append("\n".join(current))
    if not 1 <= len(sections) <= 20:
        raise ValueError("prd_design_sections_invalid")
    return sections


def review_coupon_matrix(cases, clauses):
    text = "\n".join(clauses)
    tiers = re.findall(r"(?m)^\s*([0-9]+)\s*积分兑换\s*([0-9]+)\s*[-－]\s*([0-9]+)\s*元优惠券", text)
    if not tiers:
        return cases
    targets = [case for case in cases if all(label in case["title"] for label in ("优惠券", "兑换"))
               and all(level in " ".join(case["steps"]) for level, _, _ in tiers)]
    if len(targets) != 1:
        raise ValueError("coupon_matrix_case_unverified")
    target, = targets
    fixtures = "；".join(f"{points} 积分对应满 {minimum} 减 {off} 元券" for points, minimum, off in tiers)
    amended = dict(target,
        precondition=target["precondition"] + "。每档分别准备积分恰好等于兑换门槛、比门槛少 1 分的 QA 数据；各分支独立。",
        steps=[
            "打开创造积分页的「兑好礼」，核对三档对应关系：" + fixtures + "。",
            "对每一档，使用少 1 分的数据查看对应券，检查积分不足的提示及兑换记录。",
            "对每一档，切换到恰好达门槛的数据，打开兑换弹窗并取消，核对积分、兑换记录及弹窗状态。",
            "对每一档，重新打开兑换弹窗并确认，核对成功提示、该档扣分、积分流水及兑换记录中的券。",
        ],
        expected="三档券均符合 " + fixtures + "。少 1 分不可兑换且不新增兑换记录；取消后弹窗关闭，积分和记录保持；"
                 "恰好达门槛可兑换，扣除该档积分，兑换记录和扣减流水各新增一条，券金额对应本档。",
        scripts={key: {"ready": False, "reason": "三档参数化执行需核对每档 QA 数据及实际页面锚点"}
                 for key in target.get("scripts", {})})
    return [amended if case is target else case for case in cases]


def _values(item, fields):
    values = {}
    for field in fields:
        value = _value(item["fields"], field)
        if isinstance(value, dict) and set(value) <= {"link", "url", "text"}:
            value = value.get("link") or value.get("url") or value.get("text")
        values[field] = value or ""
    return values


def _write(callback, values):
    callback([{"field_key": field, "field_value": value} for field, value in values.items()])


def rehearse_link(original, url, fetch, write):
    desired = {key: url for key in original}
    current = _values(fetch(), original)
    if any(original.values()) or current not in (original, desired):
        return "draft_writeback_conflict"
    if current == original:
        _write(write, desired)
    observed = _values(fetch(), original)
    if observed != desired:
        return "draft_writeback_unverified"
    _write(write, original)
    return "draft_writeback_restored" if _values(fetch(), original) == original else "draft_restore_unverified"


def _figma_config(cfg, field, link):
    refs = link if isinstance(link, list) else [link]
    files = set()
    for raw in refs:
        url = (raw.get("link") or raw.get("url")) if isinstance(raw, dict) else raw
        if not isinstance(url, str):
            raise ValueError("figma_frame_link_required")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc not in {"www.figma.com", "figma.com"}:
            raise ValueError("figma_frame_link_required")
        file, node = knowledge_service.parse_figma_url(url)
        if not re.fullmatch(r"[A-Za-z0-9]+", file) or not re.fullmatch(r"[0-9]+:[0-9]+", node):
            raise ValueError("figma_frame_link_required")
        files.add(file)
    return dict(cfg, figma_field=field, figma_files=sorted(files))



def _selected_figma(cfg, field, rule, observed):
    approved = rule.get('figma_frame_links')
    if approved is None:
        return observed
    from .requirement_design_model import MAX_PROTOTYPES

    if not isinstance(approved, list) or not 1 <= len(approved) <= MAX_PROTOTYPES:
        raise ValueError('figma_frame_count_invalid')
    scope = _figma_config(cfg, field, approved)
    identities = {generation.prototype_reference(scope, link) for link in approved}
    if len(identities) != len(approved):
        raise ValueError('figma_duplicate_binding')
    parent = rule.get('figma_parent_link')
    if parent:
        identities.add(generation.prototype_reference(scope, parent))
    if observed:
        observed_links = observed if isinstance(observed, list) else [observed]
        try:
            matching = all(generation.prototype_reference(scope, link) in identities for link in observed_links)
        except ValueError:
            matching = False
        if not matching:
            raise ValueError('figma_binding_changed')
    return approved

def _persisted_cases_match(case_id, event, cases):
    """Compare the generated subtree using the same format as sync, preserving manual branches."""
    title, branches = persisted_outline(int(case_id))
    if title != event["title"] or not cases:
        return False
    try:
        draft = merge_design({"base": 0, "root": {"children": []}}, event["requirement_id"], cases)
        expected = _outline(draft["root"]["children"][0])
    except (KeyError, TypeError, ValueError):
        return False
    return [branch for branch in branches if branch[0] == expected[0]] == [expected]


def _finish_synced_design(cfg, policy, event, source, result, fetch, headers, cases):
    from .requirement_command_jobs import _finish_node, _finish_review_node

    pending = {**result, "status": "design_node_pending", "design_node_requested": True}
    name = policy.get("design_node_name")
    node = policy.get("design_node_id")
    if name != "测试用例设计" or not KEY.fullmatch(str(node or "")):
        return {**pending, "reason": "feishu_command_mapping_unconfigured"}
    if (source.get("requirement_ref") != {field: event[field] for field in requirement_intake.IDS}
            or source.get("title") != event["title"] or not source.get("figma_refs")):
        return {**pending, "reason": "design_inputs_changed"}
    url = result["agiletc_url"]
    case = str(policy["agiletc"]["case_id"])
    fields = policy["case_link_fields"]
    if not urlsplit(url).path.endswith(f"/{case}/undefined/0"):
        return {**pending, "reason": "agiletc_scope_mismatch"}

    def read_linked_story():
        latest = fetch()
        if _values(latest, fields) != dict.fromkeys(fields, url):
            raise ValueError("design_case_link_changed")
        return latest

    cfg = dict(cfg, clause_count=len(event["acceptance_criteria"]))
    try:
        phase = _finish_node(cfg, event["requirement_id"], name, node, read_linked_story, headers)
        if phase != "completed":
            return {**pending, "reason": phase}
        result = {**result, "status": "completed", "design_node": "completed"}
        review = policy["prd_first"].get("finish_review_node")
        if review:
            result["design_node_requested"] = True
            if not KEY.fullmatch(str(review)):
                return {**result, "status": "case_review_node_unverified"}
            if any(gap["code"] in QUALITY_GAPS | {"expectations_unresolved"} for gap in result.get("review_gaps", ())):
                return {**result, "status": "case_review_blocked", "reason": "design_coverage_unverified"}
            if not _persisted_cases_match(case, event, cases):
                return {**result, "status": "case_review_blocked", "reason": "agiletc_review_content_unverified"}
            result.update(_finish_review_node(cfg, event["requirement_id"], read_linked_story, headers,
                                              expected_id=review))
        return result
    except ValueError as error:
        if str(error) not in {"design_case_link_changed", "design_inputs_changed", "figma_frame_unavailable"} and not str(error).startswith("prd_document_"):
            raise
        return {**pending, "reason": str(error)}



def description_clauses(item):
    text = _value(item["fields"], "description", rich_text=True)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("requirement_description_required")
    structured = re.search(r"处理方案[：:]\s*(.*?)(?=验证情况[：:]|\Z)", text, re.S)
    if not structured:
        return split_prd([text], ())
    behavior = re.split(r"(?<=[。；])|，(?=(?:本次生成内容|原先选择的字体))", structured[1])
    return [part.strip() for part in behavior if part.strip()]


def advance_description(row, cfg, policy, *, story_reader):
    """Generate from an explicitly approved requirement description and finish its design node."""
    from .requirement_command_jobs import _finish_node

    story = row["story"]
    fields = policy["case_link_fields"]
    node = policy["design_node_id"]
    if policy["design_node_name"] != "测试用例设计" or not KEY.fullmatch(node):
        raise ValueError("feishu_command_mapping_unconfigured")
    cfg = {key: value for key, value in cfg.items() if key not in {
        "figma_field", "figma_files", "figma_canvas_frame", "revision_field", "scenario_field",
    }}
    cfg.update(acceptance_field="description", material_scope="prd_only",
               pilot_focus=policy.get("description_design_focus", "按飞书需求描述中的明确行为设计用例。"))
    headers = project.project_headers()
    title = policy["aliases"][0]
    doc_field = design_materials.document_field(cfg, policy)
    figma_field = policy.get("figma_field")
    keys = ["description", "planning_version", doc_field, *fields]
    if figma_field:
        keys.append(figma_field)

    def read():
        item = story_reader(cfg, story, keys, headers)
        if item.get("name") != title:
            raise ValueError("feishu_story_mismatch")
        return item

    def source(item):
        description = description_clauses(item)
        try:
            material = design_materials.document_material(cfg, item, policy)
            clauses, images = material.clauses + description, material.images
        except ValueError as error:
            if str(error) != "prd_document_required":
                raise
            clauses, images = description, ()
        event, _ = _item(cfg, item, story, document_clauses=clauses)
        revision = design_materials.approval_revision(item, clauses, cfg, policy, images=images) if images else None
        return requirement_intake._event(event), images, revision

    before = read()
    event, images, revision = source(before)
    command = prior = json.loads(row["result"])
    version = planning_version(before)
    if (prior.get("material_revision", event["revision"]) != event["revision"]
            or prior.get("prd_review_revision") != revision):
        if prior.get("agiletc_url"):
            return {"status": "description_changed"}
        prior = {}
    description = _value(before["fields"], "description", rich_text=True)
    cfg["pilot_focus"] += "\n飞书需求描述原文，背景和验证情况用于准备数据：" + description[:1800]
    if node not in {value["id"] for value in before["current_nodes"]}:
        completed = any(value.get("id") == node and value.get("actual_finish_time")
                        for value in (before.get("workflow_infos") or {}).get("workflow_nodes", ()))
        if not completed or not prior.get("agiletc_url"):
            return {"status": "stage_changed"}

    selected = design_materials.discover_figma(cfg, before, event["acceptance_criteria"], policy)
    active_cfg = design_materials.generation_scope(cfg, selected)
    active_cfg["prd_images"] = images
    if selected.links and figma_field:
        active_cfg["figma_field"] = figma_field
    if not selected.links:
        active_cfg["material_scope"] = "description_only"
    receipt = prior.get("design") or {}
    if receipt.get("status") != "design_completed":
        receipt = generation.create_design(active_cfg, event, selected.links or None)
    evidence = {"design": receipt, "material_revision": event["revision"], "design_material_source": "feishu_description",
                "prd_review_revision": revision, "prd_image_count": len(images)}
    if receipt["status"] != "design_completed":
        return {**evidence, "status": receipt["status"], "case_count": 0, "review_gaps": []}
    frozen, saved = requirement_design.completed_design(row["owner"], receipt["source_id"], receipt["design_id"])
    checked_frames = {}
    result = saved["result"]
    cases = result["cases"]
    gaps = requirement_coverage.review_gaps(result, policy.get("required_platforms", ()))
    evidence.update(case_count=len(cases), review_gaps=gaps)
    if version:
        evidence["planning_version_ids"] = [version]
    stats = requirement_coverage.design_sync_coverage(result, command, gaps)
    if stats:
        evidence["design_sync_coverage"] = stats
    if not cases or (not stats.get("eligible") and any(gap["code"] in QUALITY_GAPS for gap in gaps)):
        return {**evidence, "status": "prd_design_coverage_pending"}

    def read_verified():
        item = read()
        latest, _, latest_revision = source(item)
        if (latest["revision"] != event["revision"] or latest_revision != revision or planning_version(item) != version
                or (figma_field and _value(item["fields"], figma_field) != _value(before["fields"], figma_field))):
            raise ValueError("description_changed")
        if selected.links or frozen.get("figma_refs"):
            try:
                design_materials.verify_bound_frames(active_cfg, frozen, checked_frames, links=selected.links)
            except ValueError:
                raise ValueError("description_changed") from None
        return item

    try:
        linked = _values(read_verified(), fields)
    except ValueError as error:
        if str(error) != "description_changed":
            raise
        return {**evidence, "status": "description_changed"}
    try:
        url = prior.get("agiletc_url") or sync_bound_case(
            dict(policy["agiletc"], root_title=title), policy["requirement_url"], story, cases)
    except ValueError as error:
        if str(error) != "agiletc_persisted_readback_mismatch":
            raise
        return {**evidence, "status": "agiletc_design_persist_pending"}
    evidence["agiletc_url"] = url
    if any(value not in ("", url) for value in linked.values()):
        return {**evidence, "status": "draft_writeback_conflict"}
    empty = {key: url for key, value in linked.items() if not value}
    if empty:
        if _values(read_verified(), fields) != linked:
            return {**evidence, "status": "draft_writeback_conflict"}
        path = f"/open_api/{cfg['project_key']}/work_item/story/{story}"
        _write(lambda updates: project.project_put_item(path, {"update_fields": updates}, headers=headers), empty)

    def read_linked():
        item = read_verified()
        if _values(item, fields) != dict.fromkeys(fields, url):
            raise ValueError("design_case_link_changed")
        return item

    try:
        phase = _finish_node(dict(cfg, clause_count=len(event["acceptance_criteria"])),
                             story, policy["design_node_name"], node, read_linked, headers)
    except ValueError as error:
        if str(error) not in {"description_changed", "design_case_link_changed"}:
            raise
        return {**evidence, "status": str(error)}
    if phase != "completed":
        return {**evidence, "status": "design_node_pending", "reason": phase}
    return {**evidence, "status": "completed", "design_node": "completed"}

def advance(row, cfg, policy, *, story_reader):
    rule = policy["prd_first"]
    story = row["story"]
    chapter = rule["figma_field"]
    version = str(rule["planning_version_id"])
    fields = list(policy["case_link_fields"])
    if cfg["work_item_type_key"] != "story" or not fields or not all(KEY.fullmatch(key) for key in [chapter, *fields]):
        return {"status": "feishu_command_mapping_unconfigured"}
    search_cfg = cfg
    cfg = {k: v for k, v in cfg.items() if k not in {
        "figma_field", "figma_canvas_frame", "figma_files", "revision_field", "scenario_field",
    }}
    cfg["acceptance_field"] = rule.get("acceptance_field", cfg["acceptance_field"])
    cfg["acceptance_field"] = design_materials.document_field(cfg, rule)
    cfg["pilot_focus"] = rule["focus"]
    headers = project.project_headers()

    def fetch():
        item = story_reader(cfg, story, ["description", "planning_version", cfg["acceptance_field"], chapter, *fields], headers)
        if planning_version(item) != version or item["name"] not in policy["aliases"]:
            raise ValueError("prd_design_story_changed")
        return item

    def write(changes):
        path = f"/open_api/{cfg['project_key']}/work_item/story/{story}"
        project.project_put_item(path, {"update_fields": changes}, headers=headers)

    item = fetch()
    prior = json.loads(row["result"])
    finish_design = rule.get("finish_design_node") is True
    resume = (finish_design and prior.get("design_node_requested") is True
              and prior.get("design") and prior.get("agiletc_url"))
    link = _value(item["fields"], chapter)
    if "draft_original" in prior and prior.get("draft_writeback") != "draft_writeback_restored":
        if set(prior["draft_original"]) != set(fields):
            return {"status": "draft_writeback_conflict"}
        state = rehearse_link(prior["draft_original"], prior["agiletc_url"], fetch, write)
        if state != "draft_writeback_restored":
            return {"status": state}
        return {"status": "awaiting_figma", "draft_writeback": state}
    review_id = rule.get("finish_review_node")
    review_nodes = [node for node in (item.get("workflow_infos") or {}).get("workflow_nodes", ())
                    if node.get("id") == review_id] if review_id else []
    active_nodes = {node.get("id") for node in item.get("current_nodes", [])}
    if not active_nodes & set(rule["allowed_nodes"]) and not (
            resume and review_nodes and (review_id in active_nodes or review_nodes[0].get("actual_finish_time"))):
        return {"status": "stage_changed"}

    try:
        material = design_materials.document_material(cfg, item, rule)
        prd, cfg["prd_images"] = material.clauses, material.images
    except ValueError as error:
        if str(error).startswith("prd_document_"):
            if resume:
                return {"status": "design_node_pending", "reason": str(error)}
            return {"status": "awaiting_materials", "materials": [
                {"source": "prd", "status": "blocked", "reason": str(error)},
            ]}
        raise
    if rule.get("figma_frame_links"):
        try:
            selected = design_materials.FigmaDesign(_selected_figma(cfg, chapter, rule, link), "feishu", "")
        except ValueError as error:
            selected = design_materials.FigmaDesign(reason=str(error))
    else:
        selected = design_materials.discover_figma(search_cfg, item, prd, {**policy, **rule})
    revision = design_materials.approval_revision(item, prd, cfg, rule, images=material.images)
    evidence = {"prd_review_revision": revision, "prd_image_count": len(material.images)}

    def confirmation():
        return {**design_materials.confirmation(item, prd, selected, cfg, rule),
                "confirmation_revision": revision, "prd_image_count": len(material.images)}

    if resume and not selected.links:
        return {"status": "design_node_pending", "reason": selected.reason}
    approved = prior.get("prd_only_revision") == revision
    if not selected.links and not approved:
        return confirmation()
    if not selected.links and prior.get("prd_only_completed") == revision:
        return {"status": "prd_only_design_synced"}

    event, _ = _item(cfg, item, story, document_clauses=prd)
    event["acceptance_criteria"] = split_prd(event["acceptance_criteria"], rule.get("headings", ()))
    event = requirement_intake._event(event)
    checked_frames = {}

    def checked_story(*, same_stage=False):
        latest = fetch()
        if not design_materials.current_inputs_match(cfg, rule, item, latest, revision,
                                                    embedded=True, same_stage=same_stage):
            raise ValueError("design_inputs_changed")
        design_materials.verify_bound_frames(cfg, source, checked_frames, links=selected.links)
        return latest

    if resume:
        cfg = design_materials.generation_scope(cfg, selected)
        receipt = prior["design"]
        source, saved = requirement_design.completed_design(row["owner"], receipt["source_id"], receipt["design_id"])
        used = {(ref.get("file_key"), ref.get("node_id")) for ref in source.get("figma_refs", ())}
        saved_images = [(entry.get("caption"), entry.get("sha256"))
                        for entry in source.get("prototypes", ()) if entry.get("kind") == "prd_image"]
        if (used != {knowledge_service.parse_figma_url(value) for value in selected.links}
                or prior.get("prd_review_revision", revision) != revision
                or saved_images != [(image.caption, image.sha256) for image in material.images]):
            return {"status": "design_node_pending", "reason": "design_inputs_changed"}
        existing = {key: prior[key] for key in ("design", "agiletc_url", "review_gaps", "case_count") if key in prior}
        existing.update(evidence, planning_version_ids=[version])
        cases = saved["result"]["cases"]
        # Resume from saved evidence, not an old receipt that may omit coverage gaps.
        existing["review_gaps"] = requirement_coverage.review_gaps(saved["result"], policy["required_platforms"])
        stats = requirement_coverage.design_sync_coverage(saved["result"], prior, existing["review_gaps"])
        if stats:
            existing["design_sync_coverage"] = stats
        if not stats.get("eligible") and any(gap["code"] in QUALITY_GAPS for gap in existing["review_gaps"]):
            return {**existing, "status": "prd_design_coverage_pending"}
        if rule.get("finish_review_node") and not source.get("expand_coupon_tiers"):
            try:
                cases = review_coupon_matrix(cases, event["acceptance_criteria"])
            except ValueError:
                return {**existing, "status": "design_node_pending", "reason": "design_inputs_changed"}
        return _finish_synced_design(cfg, policy, event, source, existing, checked_story, headers, cases)
    base_cfg = cfg
    cfg = design_materials.generation_scope(base_cfg, selected)
    if selected.links:
        cfg["figma_field"] = chapter
        # Old Figma pilots used the presence of this key to opt into tier
        # expansion. Keep that choice, discard the count, and honor an explicit opt-out.
        if rule.get("expand_coupon_tiers", "figma_case_limit" in rule) is True:
            cfg["expand_coupon_tiers"] = True
            cfg["pilot_focus"] = rule.get("figma_focus", cfg["pilot_focus"])
            cfg["design_evidence_notes"] = rule.get("figma_review_notes", [])
    link = selected.links or None
    try:
        receipt = generation.create_design(cfg, event, link)
    except ValueError as error:
        if not str(error).startswith("figma_"):
            raise
        selected = design_materials.FigmaDesign(reason=str(error))
        if not approved:
            return confirmation()
        if prior.get("prd_only_completed") == revision:
            return {"status": "prd_only_design_synced"}
        link = None
        cfg = design_materials.generation_scope(base_cfg, selected)
        receipt = generation.create_design(cfg, event, link)
    if receipt["status"] != "design_completed":
        return receipt
    source, saved = requirement_design.completed_design(row["owner"], receipt["source_id"], receipt["design_id"])
    design = saved["result"]
    gaps = requirement_coverage.review_gaps(design, policy["required_platforms"])
    assertions = "\n".join(case["expected"] + "\n" + "\n".join(case["steps"]) for case in design["cases"])
    for value in rule.get("mandatory_values", ()):
        if not re.search(r"(?<![0-9])" + re.escape(value) + r"(?![0-9])", assertions):
            gaps.append({"code": "scope_uncovered", "subject": value})
    case_count = len(design["cases"])
    expanded = cfg.get("expand_coupon_tiers")
    coupon_cases = (design.get("coverage") or {}).get("coupon_case_ids", [])
    if expanded and len(coupon_cases) != 9:
        gaps.append({"code": "scope_uncovered", "subject": "三档兑换的 9 个独立场景"})
    medal_cases = (design.get("coverage") or {}).get("medal_point_case_ids", [])
    if expanded and len(medal_cases) != 5:
        gaps.append({"code": "scope_uncovered", "subject": "三种积分入账和两个活动状态"})
    stats = requirement_coverage.design_sync_coverage(design, prior, gaps)
    if stats:
        evidence["design_sync_coverage"] = stats
    if not stats.get("eligible") and any(gap["code"] in QUALITY_GAPS for gap in gaps):
        return {**evidence, "status": "prd_design_coverage_pending", "design": receipt, "review_gaps": gaps,
                "case_count": case_count, "planning_version_ids": [version]}
    cases = design["cases"] if expanded else review_coupon_matrix(design["cases"], event["acceptance_criteria"])
    binding = dict(policy["agiletc"], root_title=item["name"]) if link else policy["agiletc"]
    try:
        checked_story(same_stage=True)
        url = sync_bound_case(binding, policy["requirement_url"], story, cases)
        latest = checked_story(same_stage=True)
    except ValueError as error:
        if str(error) not in {"design_inputs_changed", "figma_frame_unavailable"} and not str(error).startswith("prd_document_"):
            raise
        return {"status": "design_inputs_changed"}
    result = {**evidence, "design": receipt, "agiletc_url": url, "review_gaps": gaps,
              "case_count": case_count, "planning_version_ids": [version]}
    original = _values(latest, fields)
    if any(value not in ("", url) for value in original.values()):
        return {**result, "status": "draft_writeback_conflict"}
    empty = {key: url for key, value in original.items() if not value}
    if empty:
        _write(write, empty)
    verified = _values(fetch(), fields) == {key: url for key in fields}
    if not verified:
        return {**result, "status": "figma_writeback_pending" if link else "prd_writeback_pending"}
    if not link:
        return {**result, "status": "prd_only_design_synced", "prd_only_completed": revision}
    if finish_design:
        return _finish_synced_design(cfg, policy, event, source, result, checked_story, headers, cases)
    return {**result, "status": "figma_design_synced"}
