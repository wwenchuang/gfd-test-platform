"""Verify the PRD and discover reviewable Figma frames for a Feishu design task."""
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from hashlib import sha256
import json
import math
import os
import re
import unicodedata
from urllib.parse import urlsplit

from . import feishu_project_client, feishu_wiki_acceptance, knowledge_service
from .feishu_requirement_sync import KEY, _scoped_id, _value
from .requirement_qa_report import planning_version

FIGMA_URL = re.compile(r'https://(?:www\.)?figma\.com/(?:design|file|proto)/[^\s)\]<>，。；）]+')
VERSION = re.compile(r'(?<![a-z0-9.])v?(\d+\.\d+\.\d+)(?![\d.])', re.I)
FRAME_ID = re.compile(r'\d+:\d+')
FILE_KEY = re.compile(r'[A-Za-z0-9]{1,100}')


@dataclass
class FigmaDesign:
    links: list = field(default_factory=list)
    origin: str = ""
    reason: str = "figma_not_found"
    unavailable: list = field(default_factory=list)
    candidates: list = field(default_factory=list)
    section: dict = field(default_factory=dict)


def document_field(cfg, policy=None):
    policy = policy or {}
    field_name = policy.get("prd_field", cfg.get("prd_field"))
    if field_name is None:
        acceptance = cfg.get("acceptance_field")
        field_name = acceptance if acceptance not in (None, "description") else "wiki"
    if not isinstance(field_name, str) or not KEY.fullmatch(field_name) or field_name == "description":
        raise ValueError("prd_document_field_unconfigured")
    return field_name


def design_field(cfg, policy=None):
    return (policy or {}).get("figma_field", cfg.get("figma_field"))


def _document_link(cfg, item, policy):
    raw = _value(item["fields"], document_field(cfg, policy))
    link = raw.get("link") or raw.get("url") if isinstance(raw, dict) else raw
    if not isinstance(link, str) or not link.strip().lower().startswith("https://"):
        raise ValueError("prd_document_required")
    return link.strip()


def _document_links(cfg, item, policy):
    primary = _document_link(cfg, item, policy)
    additional = (policy or {}).get("additional_prd_links", ())
    if not isinstance(additional, (list, tuple)) or not all(isinstance(link, str) for link in additional):
        raise ValueError("prd_document_links_invalid")
    return list(dict.fromkeys([primary, *additional]))


def description_source(cfg, item, policy=None):
    """Only a missing document can fall back to the verified project's own description."""
    if (cfg.get('mode') != 'development_design' or cfg.get('work_item_type_key') != 'story'
            or (policy or {}).get('additional_prd_links') or (policy or {}).get('description_design')):
        return False
    fields = item.get('fields') or []
    key = document_field(cfg, policy)
    docs = [f for f in fields if isinstance(f, dict) and f.get('field_key') == key]
    if len(docs) > 1:
        raise ValueError('prd_document_field_unconfigured')
    if docs:
        raw = _value(fields, key) or _value(fields, key, rich_text=True)
        if isinstance(raw, dict) and not any(raw.values()):
            raw = None
        if raw not in (None, '', []) and not (isinstance(raw, str) and not raw.strip()):
            return False
    if not _value(fields, 'description', rich_text=True):
        return False
    _scoped_id(cfg, item)
    return True


def title_clauses(cfg, item, policy=None):
    """Only a verified, explicit version design may offer a title as its source."""
    if (not cfg.get('_allow_title_draft') or cfg.get('mode') != 'development_design'
            or cfg.get('work_item_type_key') != 'story' or (policy or {}).get('additional_prd_links')
            or (policy or {}).get('description_design') or (policy or {}).get('design_target')):
        return None
    fields = item.get('fields') or []
    for key in (document_field(cfg, policy), 'description'):
        rows = [f for f in fields if isinstance(f, dict) and f.get('field_key') == key]
        if len(rows) > 1:
            raise ValueError('prd_document_field_unconfigured')
        if not rows:
            continue
        for attr in ('field_value', 'field_value_markdown', 'field_value_mark_down'):
            raw = rows[0].get(attr)
            if isinstance(raw, dict):
                if attr != 'field_value' and set(raw) == {'markdown'}:
                    raw = raw['markdown']
                elif not any(raw.values()):
                    raw = None
            if raw in (None, '', []) or isinstance(raw, str) and not raw.strip():
                continue
            if key == 'description' and isinstance(raw, str) and re.fullmatch(r'待填(?:写)?|暂无|无|待补充|[-/—]+', raw.strip()):
                continue
            return None
    name = item.get('name')
    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 160 or len(name.strip().splitlines()) != 1
            or re.search(r'https?://|<img\b|[\x00-\x1f]', name.strip(), re.I)
            or not re.search(r'[a-zA-Z\u4e00-\u9fff]', name)
            or re.fullmatch(r'待填(?:写)?|暂无|无|待补充|未命名(?:需求)?|新建需求|需求|测试|TBD|N/?A', name.strip(), re.I)):
        return None
    _scoped_id(cfg, item)
    return ['【飞书需求标题】' + name.strip()]


def _description(item):
    raw = _value(item['fields'], 'description', rich_text=True)
    if not isinstance(raw, str) or re.search(r'!\[[^\]]*\]\(|<img\b', raw, re.I):
        raise ValueError('prd_document_description_incomplete')
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    if not lines or not any(not re.fullmatch(
            r'待填(?:写)?|暂无|无|待补充|[-/—]+|https?://\S+|\[[^\]]*\]\(https?://[^)]*\)', s, re.I)
            for s in lines):
        raise ValueError('prd_document_required')
    if any(len(s)>900 for s in lines) or len(lines)>feishu_wiki_acceptance.MAX_MATERIAL_CLAUSES:
        raise ValueError('prd_document_size_limit')
    return lines


def document(cfg, item, policy=None):
    if description_source(cfg, item, policy):
        return _description(item)
    primary, *additional = _document_links(cfg, item, policy)
    clauses = feishu_wiki_acceptance.read_wiki_clauses(primary)
    for link in additional:
        clauses.extend(["【关联需求文档】", *feishu_wiki_acceptance.read_wiki_clauses(link)])
    return clauses


def _registered_story_prd(cfg, item, link):
    """Allow extra figures only for a project's own registered design document."""
    if (cfg.get("mode") not in ("development_design", "qa_build_smoke") or cfg.get("work_item_type_key") != "story"
            or not cfg.get("project_key") or not cfg.get("app_id") or not cfg.get("user_id")
            or os.environ.get("MIDSCENE_FEISHU_DOCS_IDENTITY") != "user"):
        return False
    _scoped_id(cfg, item)
    # Check the exact tenant and document allowlist before selecting the larger budget.
    return feishu_wiki_acceptance.wiki_reference(link)[0] == "user"


def document_material(cfg, item, policy=None):
    if title := title_clauses(cfg, item, policy):
        return feishu_wiki_acceptance.DocumentMaterial(title)
    if description_source(cfg, item, policy):
        return feishu_wiki_acceptance.DocumentMaterial(_description(item))
    primary, *additional = _document_links(cfg, item, policy)
    policy = policy or {}
    large = policy.get("large_prd") is True
    if "large_prd" not in policy and not additional and "design_target" not in policy:
        large = _registered_story_prd(cfg, item, primary)
    options = {"large_prd": True} if large else {}
    limit = feishu_wiki_acceptance.MAX_PRD_IMAGES if large else feishu_wiki_acceptance.MAX_EMBEDDED
    # Linked documents retain their existing combined image budget.
    if additional:
        limit = min(limit, 48)
    clauses, images = [], []
    for index, link in enumerate([primary, *additional]):
        part = feishu_wiki_acceptance.read_wiki_material(link, **options)
        if index:
            clauses.append("【关联需求文档】")
        clauses.extend(part.clauses)
        images.extend(feishu_wiki_acceptance.DocumentImage(
            f"关联需求文档 {index} · {entry.caption}", entry.png) if index else entry for entry in part.images)
        if (len(clauses) > feishu_wiki_acceptance.MAX_MATERIAL_CLAUSES or len(images) > limit
                or (large and sum(len(entry.png) for entry in images) > feishu_wiki_acceptance.MAX_PRD_IMAGE_BYTES)):
            raise ValueError("prd_document_size_limit")
    return feishu_wiki_acceptance.DocumentMaterial(clauses, tuple(images))


def approval_revision(item, prd, cfg, policy=None, *, images=()):
    link = urlsplit('title://feishu/title' if title_clauses(cfg, item, policy) else
                    'description://feishu/description' if description_source(cfg, item, policy)
                    else _document_link(cfg, item, policy))
    planning = _value(item["fields"], "planning_version")
    versions = sorted({str(value) for value in planning if type(value) in (str, int)}) if isinstance(planning, list) else []
    value = [str(item.get("id", "")), versions, link.netloc.lower(), link.path.rstrip("/"), prd]
    if images:
        value.append([(image.caption, image.sha256) for image in images])
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def current_inputs_match(cfg, policy, before, latest, revision, *, embedded=False, same_stage=True):
    active = lambda item: {node.get("id") for node in item.get("current_nodes", ()) if isinstance(node, dict)}
    field_name = design_field(cfg, policy)
    if before.get("name") != latest.get("name") or (same_stage and active(before) != active(latest)):
        return False
    if field_name and _value(before["fields"], field_name) != _value(latest["fields"], field_name):
        return False
    if embedded:
        material = document_material(cfg, latest, policy)
        return approval_revision(latest, material.clauses, cfg, policy, images=material.images) == revision
    prd = document(cfg, latest, policy)
    return approval_revision(latest, prd, cfg, policy) == revision


def _reference(raw):
    raw = raw.get("link") or raw.get("url") if isinstance(raw, dict) else raw
    if not isinstance(raw, str) or not FIGMA_URL.fullmatch(raw):
        raise ValueError("figma_frame_link_required")
    address = urlsplit(raw)
    if address.netloc.lower() not in {"www.figma.com", "figma.com"}:
        raise ValueError("figma_frame_link_required")
    key, node = knowledge_service.parse_figma_url(raw)
    if not FILE_KEY.fullmatch(key) or (node and not FRAME_ID.fullmatch(node)):
        raise ValueError("figma_frame_link_required")
    return key, node


def _label(value):
    value = VERSION.sub("", str(value or "").lower())
    value = re.sub(r'[^\w\u4e00-\u9fff]', '', value).replace('_', '')
    return re.sub(r'(需求方案|需求|设计稿|方案)$', '', value)


def _version(item, policy):
    declared = policy.get("figma_search_version")
    if declared:
        match = VERSION.search(str(declared))
        return match[1] if match else ""
    planned = planning_version(item)
    project = item.get("project_key")
    for field_value in item.get("relation_fields_detail") or ():
        if field_value.get("field_key") != "planning_version":
            continue
        for value in field_value.get("detail") or ():
            if str(value.get("story_id")) != planned:
                continue
            match = VERSION.search(str(value.get("name") or value.get("work_item_name") or ""))
            if match:
                return match[1]
            kind = value.get("work_item_type_key")
            if (not isinstance(project, str) or not KEY.fullmatch(project)
                    or value.get("project_key") != project or not isinstance(kind, str) or not KEY.fullmatch(kind)):
                continue
            try:
                data = feishu_project_client.project_post(f"/open_api/{project}/work_item/{kind}/query",
                    {"work_item_ids": [int(planned)], "fields": ["name"]}).get("data") or []
            except (RuntimeError, OSError, ValueError):
                continue
            matched = [row for row in data if isinstance(row, dict) and str(row.get("id")) == planned
                       and row.get("project_key") == project and row.get("work_item_type_key") == kind]
            if len(matched) == 1 and (match := VERSION.search(str(matched[0].get("name") or ""))):
                return match[1]
    return ""


def _named_sets(root, names, release, parent_versions=()):
    if not isinstance(root, dict) or not knowledge_service.figma_node_visible(root):
        return
    match = VERSION.search(str(root.get("name") or ""))
    versions = (*parent_versions, match[1]) if match else parent_versions
    if release and versions and any(value != release for value in versions):
        return
    if root.get("type") in {"CANVAS", "SECTION", "FRAME"} and _label(root.get("name")) in names:
        if not release or release in versions:
            yield root
            return
    for child in root.get("children") or ():
        yield from _named_sets(child, names, release, versions)


def _frames(node):
    if not isinstance(node, dict) or not knowledge_service.figma_node_visible(node):
        return []
    if node.get("type") == "FRAME" and FRAME_ID.fullmatch(str(node.get("id", ""))):
        return [node["id"]]
    if node.get("type") not in {"CANVAS", "SECTION", "GROUP"}:
        return []
    if node.get("type") == "CANVAS" and _canvas_layout(node)[0]:
        return []  # A named multi-story canvas is never itself a set of story frames.
    return [node_id for child in node.get("children") or () for node_id in _frames(child)]


def _canvas_layout(canvas):
    """Find a named visual section when a Figma page uses title banners instead of sections."""
    banners, frames = [], []
    for child in canvas.get("children") or ():
        if (not isinstance(child, dict) or child.get("type") != "FRAME"
                or not FRAME_ID.fullmatch(str(child.get("id", "")))):
            continue
        layers = [layer for layer in child.get("children") or () if isinstance(layer, dict)]
        children = [layer for layer in layers if knowledge_service.figma_node_visible(layer)]
        visible = knowledge_service.figma_node_visible(child)
        single = (children or layers)[0] if len(children or layers) == 1 else {}
        bounds = child.get("absoluteBoundingBox")
        if not isinstance(bounds, dict):
            bounds = {}
        x, y, width, height = (bounds.get(key) for key in ("x", "y", "width", "height"))
        if (not all(type(value) in (int, float) and math.isfinite(value) for value in (x, y, width, height))
                or width <= 0 or height <= 0):
            if single.get("type") in {"TEXT", "COMPONENT", "INSTANCE"}:
                # This layer might be a divider. Without bounds no partition is safe.
                return [(0, 0, 0, 0, "")], []
            continue
        if width >= height * 4 and single.get("type") in {"TEXT", "COMPONENT", "INSTANCE"}:
            # Components and hidden headings stop adjacent sections. Only visible text can select a section.
            title = single.get("characters") if visible and children and single.get("type") == "TEXT" else ""
            banners.append((x, y, x + width, y + height, title.strip() if isinstance(title, str) else ""))
        elif visible:
            frames.append((x, y, x + width, y + height, child["id"]))
    return banners, frames


def _banner_frames(banners, frames, banner):
    left, top, right, bottom, _ = banner
    for other in banners:
        x, y, end, base, _ = other
        if other is not banner and x < right and end > left and y < bottom and base > top:
            return []
    limit = min((y for x, y, end, _, _ in banners if y > top and x < right and end > left), default=math.inf)
    return [node for x, y, end, base, node in sorted(frames, key=lambda row: (row[1], row[0]))
            if left <= x and end <= right and bottom <= y and base <= limit]


def _canvas_section_frames(canvas, names):
    banners, frames = _canvas_layout(canvas)
    matches = [banner for banner in banners if _label(banner[4]) in names]
    return _banner_frames(banners, frames, matches[0]) if len(matches) == 1 else []


def _banner_label(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    value = re.sub(r'^(?:客户端侧?|移动端|服务端|前端|后端)\s*:\s*', '', value)
    return re.sub(r'模块$', '', _label(value))


def _mobile_story(cfg, item, policy):
    if (cfg.get("mode") != "development_design" or not cfg.get("app_id") or not cfg.get("project_key")
            or cfg.get("work_item_type_key") != "story" or not planning_version(item)
            or "design_target" in cfg or "design_target" in policy):
        return False
    try:
        return bool(_scoped_id(cfg, item))
    except ValueError:
        return False


def _flow_match(title, canvas, names, release):
    """Require agreement of story, release page and a standalone heading, not substring similarity."""
    raw = unicodedata.normalize("NFKC", str(canvas.get("name") or ""))
    if not release or set(VERSION.findall(raw)) != {release}:
        return False
    if re.search(r"[+&、,|/]|以及|和", title) or set(VERSION.findall(title)) - {release}:
        return False
    normalized = _banner_label(title)
    if not normalized or normalized not in {_banner_label(part) for part in re.split(r"[+&、,|/]", raw)}:
        return False
    if normalized in names and len(normalized) >= 4:
        return True
    # Change only the process qualifier, preserving the complete device and operation.
    return (normalized.endswith("新流程") and len(normalized[:-3]) >= 4
            and normalized[:-3] + "流程优化" in names)


def _shared_part_matches(part, names):
    """A partial textual match may suggest a shared banner, never authorize it."""
    if len(part) < 4:
        return False
    for name in names:
        if name == part:
            return True
        # A device/platform qualifier can be present on only one side of a title.
        left, right = (re.sub('[a-z0-9]+', '', value) for value in (name, part))
        if min(len(left), len(right)) < 6:
            continue
        overlap = sum(block.size for block in SequenceMatcher(None, left, right).get_matching_blocks()
                      if block.size >= 2)
        if overlap >= 6 and overlap >= 0.75 * max(len(left), len(right)):
            return True
    return False


def _official_banner(cfg, item, prd, policy, key, canvas, version, release, banners, frames, links, unavailable):
    """Resolve one official page, never joining independent stories on that page."""
    from .requirement_design_model import MAX_PROTOTYPES, MAX_SECTION_FRAMES

    rejected = FigmaDesign(reason="figma_search_ambiguous", unavailable=unavailable)
    planned = _value(item["fields"], "planning_version")
    target = policy.get("agiletc") or {}
    if (not isinstance(target, dict) or not isinstance(planned, list) or not planned
            or any(type(v) not in (int, str) or not re.fullmatch(r'[0-9]+', str(v)) for v in planned)):
        return FigmaDesign(reason="figma_version_unverified")
    target_id = str(target.get("create_for_version") or "")
    if target_id:
        if target_id not in {str(v) for v in planned}:
            return FigmaDesign(reason="figma_version_unverified")
        label = VERSION.fullmatch(str(target.get("version_label") or ""))
        if target.get("version_label") and not label:
            return FigmaDesign(reason="figma_version_unverified")
        if label:
            if release and release != label[1]:
                return FigmaDesign(reason="figma_version_unverified")
            release = label[1]
    elif not planning_version(item):
        return FigmaDesign(reason="figma_version_unverified")
    if not release or set(VERSION.findall(str(canvas.get("name") or ""))) != {release}:
        return FigmaDesign(reason="figma_version_unverified")
    names = {_banner_label(n) for n in [item.get("name"), *policy.get("aliases", ())]} - {""}
    matches = []
    for banner in banners:
        label = unicodedata.normalize("NFKC", banner[4])
        if not label or len(label) > 200:
            continue
        parts = re.split(r'[+&、,|/]|以及|和', label)
        if len(parts) == 1 and (_banner_label(label) in names or
                                (_mobile_story(cfg, item, policy) and _flow_match(label, canvas, names, release))):
            matches.append((banner, False))
        elif len(parts) > 1 and any(_shared_part_matches(_banner_label(p), names) for p in parts):
            matches.append((banner, True))
    if len(matches) != 1:
        return rejected
    banner, shared = matches[0]
    document_title = next(iter(prd[0].splitlines()), "").strip() if prd else ""
    if 3 <= len(document_title) <= 40 and any(
            other is not banner and _banner_label(other[4]) == _banner_label(document_title)
            for other in banners):
        return rejected
    members = _banner_frames(banners, frames, banner)
    if not members or len(members) != len(set(members)):
        return rejected
    section = {}
    if len(members) > MAX_PROTOTYPES:
        if (shared or unavailable or len(members) > MAX_SECTION_FRAMES or not _mobile_story(cfg, item, policy)
                or not isinstance(version, str) or not version.strip() or key not in cfg.get("figma_files", ())
                or not FRAME_ID.fullmatch(str(canvas.get("id") or "")) or canvas["id"] in members):
            return FigmaDesign(reason="figma_frame_count_invalid")
        section = dict(file_key=key, canvas=canvas["id"], frames=members, version=version)
    if any(k != key or n not in [canvas['id'], *members] for k, n, _ in links):
        return rejected
    if not shared:
        return FigmaDesign([_url(key, frame) for frame in members], "feishu", "", unavailable, section=section)
    if not version or not item.get('id') or not planned:
        return rejected
    try:
        material = approval_revision(item, prd, cfg, policy)
    except ValueError:
        return rejected
    by_id = {node["id"]: node for node in canvas["children"] if isinstance(node, dict)
             and node.get("id") in members}
    choices = [dict(id=n, name=str(by_id[n].get("name") or n)[:200], url=_url(key, n)) for n in members]
    candidate = dict(heading=banner[4], canvas=canvas['id'], file_key=key, release=release,
                     members=members, frames=choices)
    signature = [cfg.get('project_key'), cfg.get('app_id'), item['id'], item.get('name'), material,
                 target_id, version, canvas.get('name'), banner, candidate,
                 [by_id[n].get('absoluteBoundingBox') for n in members]]
    candidate["revision"] = sha256(json.dumps(signature, sort_keys=True, ensure_ascii=False,
                                                separators=(",", ":")).encode()).hexdigest()
    rejected.candidates.append(candidate)
    return rejected


def selected_section(cfg, item, prd, policy, selection):
    """Re-read the official page. Accept only frame IDs from the current proposal."""
    from .requirement_design_model import MAX_PROTOTYPES

    rejected = FigmaDesign(reason="figma_binding_changed")
    if not isinstance(selection, dict) or set(selection) != {"revision", "frames"}:
        return rejected
    revision, frames = selection["revision"], selection["frames"]
    if (not isinstance(revision, str) or not re.fullmatch(r'[0-9a-f]{64}', revision)
            or not isinstance(frames, list) or not 1 <= len(frames) <= MAX_PROTOTYPES
            or not all(isinstance(n, str) and FRAME_ID.fullmatch(n) for n in frames)
            or len(frames) != len(set(frames))):
        return rejected
    raw = _value(item['fields'], design_field(cfg, policy))
    if isinstance(raw, list):
        raw = raw[0] if len(raw) == 1 else None
    try:
        key, node = _reference(raw)
    except ValueError:
        return rejected
    if key not in (cfg.get("figma_files") or ()) or not node:
        return rejected
    current = discover_figma(cfg, item, prd, policy, accept_linked_group=True, include_prd_links=True)
    if len(current.candidates) != 1:
        return rejected
    proposal = current.candidates[0]
    if proposal["revision"] != revision or not set(frames) <= set(proposal["members"]):
        return rejected
    for clause in prd:
        for url in FIGMA_URL.findall(clause):
            try:
                k, n = _reference(url)
            except ValueError:
                continue
            if k == key and n != node and n not in frames:
                return rejected
    return FigmaDesign([_url(key, frame) for frame in proposal["members"] if frame in frames],
                       "feishu", "", current.unavailable)


def _pinned_link(item, policy, authored):
    planning = _value(item["fields"], "planning_version")
    link = authored[0] if len(authored) == 1 else None
    if isinstance(link, dict):
        link = link.get("link") or link.get("url")
    if (not isinstance(link, str) or sha256(link.encode()).hexdigest() != policy["figma_link_sha256"]
            or not isinstance(planning, list) or len(planning) != 1
            or str(planning[0]) != policy.get("planning_version_id")):
        raise ValueError("figma_binding_changed")
    try:
        file_key, selected_node = _reference(link)
    except ValueError:
        raise ValueError("figma_binding_changed")
    if not selected_node:
        raise ValueError("figma_binding_changed")
    return file_key, selected_node


def check_linked_design(cfg, item, policy):
    """Skip all large PRD downloads until the pinned Figma node can be read."""
    raw = _value(item["fields"], design_field(cfg, policy))
    try:
        key, node = _pinned_link(item, policy, raw if isinstance(raw, list) else [raw])
    except ValueError:
        return "figma_binding_changed"
    try:
        data = knowledge_service.figma_api_json("/files/" + key + "/nodes", {"ids": node, "depth": 1})
    except (OSError, ValueError, RuntimeError) as exc:
        if re.search(r"HTTP Error (?:403|404)\b", str(exc)):
            return "figma_file_inaccessible"
        return "figma_search_unavailable"
    nodes = data.get("nodes") if isinstance(data, dict) else None
    entry = nodes.get(node) if isinstance(nodes, dict) else None
    doc = entry.get("document") if isinstance(entry, dict) else None
    if not isinstance(doc, dict) or doc.get("id") != node or not knowledge_service.figma_node_visible(doc):
        return "figma_frame_unavailable"
    return ""


def _canvas_selection(key, canvas, selection):
    """Only import the reviewed direct child frames on this exact canvas version."""
    changed = FigmaDesign(reason="figma_binding_changed")
    if not isinstance(selection, dict) or selection.get("canvas") != canvas:
        return changed
    frames = selection.get("frames")
    from .requirement_design_model import MAX_PROTOTYPES
    if (not isinstance(frames, list) or not 1 <= len(frames) <= MAX_PROTOTYPES
            or not all(isinstance(i, str) and FRAME_ID.fullmatch(i) for i in frames)
            or len(set(frames)) != len(frames)):
        return changed
    try:
        data = knowledge_service.figma_api_json("/files/" + key + "/nodes", {"ids": canvas, "depth": 1})
        doc = data["nodes"][canvas]["document"]
        if (not data.get("version") or data["version"] != selection.get("version")
                or doc["id"] != canvas or doc["type"] != "CANVAS" or not knowledge_service.figma_node_visible(doc)):
            return changed
        actual = [child["id"] for child in doc["children"]
                  if child.get("type") == "FRAME" and knowledge_service.figma_node_visible(child)]
        if any(actual.count(i) != 1 for i in frames):
            return changed
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError):
        return FigmaDesign(reason="figma_search_unavailable")
    return FigmaDesign([_url(key, i) for i in frames], "feishu", "")


def discover_figma(cfg, item, prd, policy, *, accept_linked_group=False, include_prd_links=False):
    from .requirement_design_model import MAX_PROTOTYPES

    field_name = design_field(cfg, policy)
    declared = _value(item["fields"], field_name) if field_name else None
    authored = declared if isinstance(declared, list) else [declared] if declared else []
    allowed = set(cfg.get("figma_files") or ())
    pinned_link = "figma_link_sha256" in policy
    if pinned_link:
        # Project files stay unchanged. An explicit policy is scoped to the
        # current story’s single planning version and its exact authored link.
        try:
            file_key, _ = _pinned_link(item, policy, authored)
        except ValueError:
            return FigmaDesign(reason="figma_binding_changed")
        allowed = {file_key}
    if "figma_canvas_selection" in policy:
        if not pinned_link or any(FIGMA_URL.search(clause) for clause in prd):
            return FigmaDesign(reason="figma_binding_changed")
        return _canvas_selection(file_key, _reference(authored[0])[1], policy["figma_canvas_selection"])
    if any(not isinstance(key, str) or not FILE_KEY.fullmatch(key) for key in allowed):
        return FigmaDesign(reason="figma_frame_out_of_scope")
    evidence = ""
    unavailable = []
    references = []
    try:
        references = [_reference(raw) for raw in authored]
        if references and any(allowed and key not in allowed for key, node in references):
            references = []
            evidence = "figma_frame_out_of_scope"
    except ValueError:
        evidence = "figma_frame_link_required"
    canvas = cfg.get("figma_canvas_frame") or {}
    legacy_canvas = len(references) == 1 and references[0] == (canvas.get("file_key"), canvas.get("canvas_id"))
    if legacy_canvas and not include_prd_links:
        return FigmaDesign(authored, "feishu", "")
    if len(authored) > MAX_PROTOTYPES:
        evidence = "figma_frame_count_invalid"
        references = []

    names = {_label(name) for name in [item.get("name"), *policy.get("aliases", ())]} - {""}
    document_title = next(iter(prd[0].splitlines()), "").strip() if prd else ""
    canvas_names = names | ({_label(document_title)} if 3 <= len(document_title) <= 40 else set())
    release = _version(item, policy)
    links = []
    for raw in dict.fromkeys(url for clause in prd for url in FIGMA_URL.findall(clause)):
        if len(links) >= MAX_PROTOTYPES:
            return FigmaDesign(reason="figma_search_ambiguous")
        try:
            key, node_id = _reference(raw)
        except ValueError:
            continue
        if not allowed or key in allowed:
            links.append((key, node_id, raw))
        elif include_prd_links:
            unavailable.append(dict(source="prd", file_key=key, node_id=node_id, reason="figma_frame_out_of_scope"))

    cache = {}
    versions = {}
    errors = False

    def load_tree(key, node_id=""):
        nonlocal errors
        query = {"ids": node_id} if node_id else {"depth": 3}
        if (key, node_id) not in cache:
            try:
                data = knowledge_service.figma_api_json("/files/" + key, query)
                cache[key, node_id] = data.get("document")
                versions[key, node_id] = data.get("version")
            except (ValueError, OSError, RuntimeError, AttributeError):
                errors = True
                cache[key, node_id] = None
        return cache[key, node_id]

    def linked_frames(key, node_id, raw, *, linked_group=False, linked_canvas=False):
        found = {}
        tree = load_tree(key, node_id)
        path = knowledge_service.figma_find_node_path(tree, node_id) if node_id else []
        if path and all(knowledge_service.figma_node_visible(node) for node in path):
            versions = {m[1] for node in path if (m := VERSION.search(str(node.get("name") or "")))}
            if release and versions - {release}:
                return {}
            node = path[-1]
            if node.get("type") == "FRAME" or (linked_group and node.get("type") == "GROUP"):
                found[(key, node_id)] = [raw]
                return found
            if linked_canvas and node.get("type") == "CANVAS":
                if frames := _canvas_section_frames(node, canvas_names - {""}):
                    return {(key, node_id): [_url(key, frame) for frame in frames]}
            if node.get("type") == "SECTION" or _label(node.get("name")) in names:
                nodes = [node]
            else:
                nodes = list(_named_sets(node, names, "", ()))
        elif not node_id:
            nodes = list(_named_sets(tree, names, release))
        else:
            return {}
        for node in nodes:
            if frames := _frames(node):
                found[(key, node.get("id"))] = [_url(key, frame) for frame in frames]
        return found

    # A shared banner can group several stories. Only a verified, story-scoped
    # partition may select a subset. Moving a frame or changing the version
    # invalidates the binding instead of falling back to a name search.
    if "figma_section" in policy:
        binding = policy["figma_section"]
        rejected = FigmaDesign(reason="figma_binding_changed")
        if not isinstance(binding, dict) or len(references) != 1 or not allowed or not release:
            return rejected
        key, node_id = references[0]
        title, members, selected = (binding.get(k) for k in ("heading", "members", "frames"))
        if (not node_id or node_id != binding.get("canvas") or not isinstance(title, str)
                or not _label(title) or any(not isinstance(xs, list) or not xs
                    or not all(isinstance(x, str) and FRAME_ID.fullmatch(x) for x in xs)
                    or len(set(xs)) != len(xs) for xs in (members, selected))
                or not set(selected) <= set(members) or len(selected) > MAX_PROTOTYPES):
            return rejected
        path = knowledge_service.figma_find_node_path(load_tree(key, node_id), node_id)
        if not path:
            return FigmaDesign(reason="figma_search_unavailable" if errors else "figma_binding_changed")
        node = path[-1]
        if (node.get("type") != "CANVAS" or not all(knowledge_service.figma_node_visible(x) for x in path)
                or set(VERSION.findall(node.get("name") or "")) != {release}
                or set(_canvas_section_frames(node, {_label(title)})) != set(members)):
            return rejected
        if any(ref != (key, node_id) and (ref[0] != key or ref[1] not in selected)
               for ref in ((k, n) for k, n, _ in links)):
            return rejected
        return FigmaDesign([_url(key, frame) for frame in selected], "feishu", "", unavailable)

    if not legacy_canvas and (accept_linked_group or include_prd_links or _mobile_story(cfg, item, policy)):
        for key, node_id in references:
            if not node_id:
                continue
            path = knowledge_service.figma_find_node_path(load_tree(key, node_id), node_id)
            if not path or path[-1].get("type") != "CANVAS":
                continue
            if not all(knowledge_service.figma_node_visible(n) for n in path):
                return FigmaDesign(reason="figma_frame_unavailable")
            banners, frames = _canvas_layout(path[-1])
            if banners:
                if key not in allowed or len(references) != 1:
                    return FigmaDesign(reason="figma_search_ambiguous")
                return _official_banner(cfg, item, prd, policy, key, path[-1], versions[key, node_id],
                                        release, banners, frames, links, unavailable)

    official = {references[0]: authored} if legacy_canvas else {}
    for (key, node), raw in (() if legacy_canvas else zip(references, authored)):
        matches = linked_frames(key, node, raw, linked_group=accept_linked_group,
                                linked_canvas=accept_linked_group or include_prd_links)
        if not matches or (not node and len(matches) != 1):
            official.clear()
            break
        official.update(matches)
    if pinned_link and not official:
        return FigmaDesign(reason="figma_search_unavailable" if errors else "figma_frame_unavailable")
    if official and not include_prd_links:
        by_node = {_reference(url): url for group in official.values() for url in group}
        if len(by_node) <= MAX_PROTOTYPES:
            return FigmaDesign(list(by_node.values()), "feishu", "")
        evidence = "figma_frame_count_invalid"

    found = {}
    for key, node_id, raw in links:
        matches = linked_frames(key, node_id, raw, linked_group=include_prd_links, linked_canvas=include_prd_links)
        if include_prd_links and (not matches or (not node_id and len(matches) != 1)):
            unavailable.append(dict(source="prd", file_key=key, node_id=node_id, reason="figma_frame_unavailable"))
            continue
        found.update(matches)
    if include_prd_links and (official or found):
        combined = {_reference(url): url for group in [*official.values(), *found.values()] for url in group}
        if len(combined) <= MAX_PROTOTYPES:
            origin = "feishu_and_prd" if official and found else "feishu" if official else "prd"
            return FigmaDesign(list(combined.values()), origin, "", unavailable)
        return FigmaDesign(reason="figma_frame_count_invalid", unavailable=unavailable)
    if found:
        return _pick(found, "prd", MAX_PROTOTYPES)

    sections = []
    may_search_sections = (not authored and not links and not unavailable and not evidence and release
                           and not any(FIGMA_URL.search(clause) for clause in prd)
                           and _mobile_story(cfg, item, policy))
    for key in sorted(allowed):
        tree = load_tree(key)
        if may_search_sections:
            if (not isinstance(tree, dict) or tree.get("type") != "DOCUMENT"
                    or not knowledge_service.figma_node_visible(tree)):
                errors = True
            else:
                for page in tree.get("children") or ():
                    if (not isinstance(page, dict) or page.get("type") != "CANVAS"
                            or not knowledge_service.figma_node_visible(page)
                            or not FRAME_ID.fullmatch(str(page.get("id") or ""))
                            or set(VERSION.findall(str(page.get("name") or ""))) != {release}):
                        continue
                    banners, frames = _canvas_layout(page)
                    labels = {_banner_label(item.get("name"))}
                    if any(_flow_match(unicodedata.normalize("NFKC", b[4]), page, labels, release)
                           for b in banners):
                        sections.append(_official_banner(cfg, item, prd, policy, key, page, versions[key, ""],
                                                         release, banners, frames, [], []))
        for node in _named_sets(tree, names, release):
            if not release and planning_version(item):
                path = knowledge_service.figma_find_node_path(tree, str(node.get("id") or ""))
                if any(VERSION.search(str(layer.get("name") or "")) for layer in path):
                    evidence = "figma_version_unverified"
                    continue
            if frames := _frames(node):
                found[(key, node.get("id"))] = [_url(key, frame) for frame in frames]
    if sections:
        if errors:
            return FigmaDesign(reason="figma_search_unavailable")
        if len(sections) != 1 or found:
            return FigmaDesign(reason="figma_search_ambiguous")
        selected = sections[0]
        if selected.links:
            selected.origin = "search"
        return selected
    if not found and (errors or evidence):
        return FigmaDesign(reason="figma_search_unavailable" if errors else evidence)
    return _pick(found, "search", MAX_PROTOTYPES)


def _url(key, frame):
    return "https://www.figma.com/design/" + key + "/?node-id=" + frame.replace(":", "-")


def verify_bound_frames(cfg, source, checked, *, links=None, count=None):
    """Check only the frozen frames, never unrelated edits elsewhere in the file.

    Each pre-write read obtains a fresh Figma version per file. An immutable
    version already verified during this call needs no second PNG download.
    """
    from . import feishu_development_design as generation
    if not isinstance(source, dict):
        raise ValueError('design_inputs_changed')
    refs = source.get('figma_refs', [])
    images = source.get('prototypes', [])
    if not isinstance(refs, list) or not isinstance(images, list):
        raise ValueError('design_inputs_changed')
    from . import requirement_design as design, requirement_design_model as model
    large = 'figma_section' in source or 'verified_figma_section' in cfg or len(refs) > model.MAX_PROTOTYPES
    if large and (not design._verified_section(source)
                  or source['figma_section'] != cfg.get('verified_figma_section')):
        raise ValueError('design_inputs_changed')
    if not refs:
        if count or links or any(not isinstance(image, dict) or image.get('kind') != 'prd_image' for image in images):
            raise ValueError('design_inputs_changed')
        return
    by_file = {}
    for index, ref in enumerate(refs):
        image = images[index] if index < len(images) else None
        if not isinstance(ref, dict) or not isinstance(image, dict):
            raise ValueError('design_inputs_changed')
        key, node, version = ref.get('file_key'), ref.get('node_id'), ref.get('version')
        digest = image.get('sha256')
        if (not isinstance(key, str) or not FILE_KEY.fullmatch(key)
                or key not in (cfg.get('figma_files') or ())
                or not isinstance(node, str) or not FRAME_ID.fullmatch(node)
                or not isinstance(version, str) or not version or image.get('kind') == 'prd_image'
                or image.get('id') != 'V' + str(index+1) or not isinstance(digest, str)
                or not re.fullmatch('[a-f0-9]{64}', digest) or node in by_file.get(key, {})):
            raise ValueError('design_inputs_changed')
        by_file.setdefault(key, {})[node] = (version, digest)
    canvas = cfg.get('figma_canvas_frame') or {}
    if links is not None:
        expected = {_reference(url) for url in links}
        if canvas and expected == {(canvas.get('file_key'), canvas.get('canvas_id'))}:
            expected = {(canvas['file_key'], canvas['frame_id'])}
        if expected != {(key, node) for key, frames in by_file.items() for node in frames}:
            raise ValueError('design_inputs_changed')
    if large:
        section = source['figma_section']
        key, page = section['file_key'], section['canvas']
        if ((count is not None and count != len(refs)) or links is None
                or [_reference(u)[1] for u in links] != section['frames']):
            raise ValueError('design_inputs_changed')
        try:
            data = knowledge_service.figma_api_json('/files/' + key, {'ids': page, 'depth': 3})
            path = knowledge_service.figma_find_node_path(data.get('document'), page)
            if (not path or path[-1].get('type') != 'CANVAS'
                    or not all(knowledge_service.figma_node_visible(node) for node in path)
                    or data.get('version') != section['version']):
                raise ValueError('design_inputs_changed')
            headings, boards = _canvas_layout(path[-1])
            if sum(_banner_frames(headings, boards, b) == section['frames']
                   for b in headings if b[4]) != 1:
                raise ValueError('design_inputs_changed')
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
            if str(error) == 'design_inputs_changed':
                raise
            raise ValueError('figma_frame_unavailable') from None
        return
    for key, frames in by_file.items():
        try:
            pinned = (canvas.get('file_key') == key and list(frames) == [canvas.get('frame_id')])
            if pinned:
                _, current = generation._canvas_frame(key, canvas['canvas_id'], canvas)
            else:
                data = knowledge_service.figma_api_json('/files/' + key, {'ids': ','.join(frames)})
                current = data.get('version')
                for node in frames:
                    path = knowledge_service.figma_find_node_path(data.get('document'), node)
                    if (not path or path[-1].get('type') not in ('FRAME', 'GROUP') or
                            not all(knowledge_service.figma_node_visible(layer) for layer in path)):
                        raise ValueError('figma_frame_unavailable')
            if not isinstance(current, str) or not current:
                raise ValueError('figma_frame_unavailable')
            for node, (original, digest) in frames.items():
                if original == current or checked.get((key, node, digest)) == current:
                    continue
                target = canvas['canvas_id'] if pinned else node
                scope = cfg if pinned else {k:v for k,v in cfg.items() if k!='figma_canvas_frame'}
                latest, png = generation._prototype(scope, _url(key, target))
                if (latest.get('file_key'), latest.get('node_id'), latest.get('version')) != (key, node, current):
                    raise ValueError('figma_changed_during_snapshot')
                if sha256(png).hexdigest() != digest:
                    raise ValueError('design_inputs_changed')
                checked[key, node, digest] = current
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
            if str(error) == 'design_inputs_changed':
                raise
            raise ValueError('figma_frame_unavailable') from None
    if (count is not None and len(refs) != count) or any(
            not isinstance(image, dict) or image.get('kind') != 'prd_image' for image in images[len(refs):]):
        raise ValueError('design_inputs_changed')


def _pick(matches, origin, limit):
    unique = {frozenset(_reference(link) for link in links): links for links in matches.values()}
    if len(unique) > 1:
        return FigmaDesign(reason="figma_search_ambiguous")
    if not unique:
        return FigmaDesign()
    links = next(iter(unique.values()))
    if len(links) > limit:
        return FigmaDesign(reason="figma_frame_count_invalid")
    return FigmaDesign(links, origin, "")


def generation_scope(cfg, selected):
    cfg = {k: v for k, v in cfg.items() if k != "verified_figma_section"}
    if not selected.links:
        return dict({k: v for k, v in cfg.items() if k not in {"figma_field", "figma_files", "figma_canvas_frame"}},
                    material_scope="prd_only")
    keys = sorted({_reference(link)[0] for link in selected.links})
    result = dict(cfg, figma_files=keys, figma_field=cfg.get("figma_field") or "figma")
    if selected.section:
        section = selected.section
        if (keys != [section.get("file_key")] or keys[0] not in cfg.get("figma_files", ())
                or [_reference(link)[1] for link in selected.links] != section.get("frames")):
            raise ValueError("figma_binding_changed")
        result["verified_figma_section"] = dict(section, frames=list(section["frames"]))
    legacy = cfg.get("figma_canvas_frame") or {}
    legacy_canvas = (legacy.get("file_key"), legacy.get("canvas_id"))
    if len(selected.links) != 1 or _reference(selected.links[0]) != legacy_canvas:
        result.pop("figma_canvas_frame", None)
    return result


def confirmation(item, prd, selected, cfg, policy=None):
    result = {"status": "awaiting_design_confirmation", "confirmation_revision": approval_revision(item, prd, cfg, policy),
              "materials": [{"source": "prd", "status": "verified"},
                            {"source": "figma", "status": "waiting", "reason": selected.reason}]}
    if selected.candidates:
        result["figma_candidates"] = selected.candidates
    if version := planning_version(item):
        result["planning_version_ids"] = [version]
    return result

def approved_prd_only(owner, cfg, item_id, revision):
    from . import requirement_command_jobs as jobs
    from . import requirement_design

    key = json.dumps((cfg["project_key"], cfg["app_id"]))
    with requirement_design._db() as db:
        jobs._schema(db)
        rows = db.execute("""SELECT result FROM requirement_commands
            WHERE owner=? AND config_key=? AND story=? AND intent='design_cases'""", (owner, key, str(item_id)))
        return any(json.loads(row["result"]).get("prd_only_revision") == revision for row in rows)
