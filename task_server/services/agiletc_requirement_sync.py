"""Preserve the reviewed brain map while synchronizing the Agent's own branch."""
import copy
import hashlib
import json
from io import BytesIO
import re
import threading
import time
from urllib.parse import urlencode
from urllib.request import urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from .case_platform_auth import get_case_platform_client
from .case_platform_service import DEFAULT_CASE_PLATFORM_BASE_URL, _case_detail

SOCKET_URL = "http://qa-agiletc.gongfudou.com:8095"
QUICK_LABEL = re.compile(r"快速需求[1-9][0-9]{3}-(?:0[1-9]|1[0-2])")


def _quick_label(rule):
    label = rule.get("version_label")
    if not isinstance(label, str) or not label.startswith("快速需求"):
        return None
    if (not QUICK_LABEL.fullmatch(label) or rule.get("planning_version_label")
            or not re.fullmatch(r"[1-9][0-9]{0,19}", str(rule.get("create_for_version", "")))):
        raise ValueError("agiletc_scope_mismatch")
    return label


def _node(key, text, children=()):
    node_id = hashlib.sha256(key.encode()).hexdigest()[:20]
    return {"data": {"id": node_id, "text": text, "created": 0}, "children": list(children)}


def merge_design(document, story, cases, *, title=None):
    if not cases:
        raise ValueError("empty_agiletc_design")
    result = copy.deepcopy(document)
    root = result["root"]
    children = root["children"]
    if not isinstance(children, list) or not str(result.get("base", "")).isdigit():
        raise ValueError("invalid_agiletc_document")
    if title is not None:
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise ValueError("agiletc_requirement_title_invalid")
        root["data"]["text"] = title.strip()
    branch = _node("midscene/" + story, "测试工作台生成用例")
    ids = set()
    for case in cases:
        case_id = case["id"]
        if case_id in ids or not case["steps"]:
            raise ValueError("invalid_agiletc_cases")
        ids.add(case_id)
        key = "midscene/" + story + "/" + case_id
        steps = [_node(f"{key}/step/{i}", step) for i, step in enumerate(case["steps"], 1)]
        details = [
            _node(key + "/precondition", "前置条件", [_node(key + "/precondition/text", case["precondition"])]),
            _node(key + "/steps", "执行步骤", steps),
            _node(key + "/expected", "预期结果", [_node(key + "/expected/text", case["expected"])]),
        ]
        if case.get("source_refs"):
            details.append(_node(key + "/sources", "材料依据 " + "、".join(case["source_refs"])))
        branch["children"].append(_node(key, case["title"], details))
    node_id = branch["data"]["id"]
    existing = [index for index, child in enumerate(children) if child["data"].get("id") == node_id]
    if len(existing) > 1:
        raise ValueError("duplicate_agiletc_agent_branch")
    if existing:
        children[existing[0]] = branch
    else:
        children.append(branch)
    return result


def sync_existing(story, cases, read, save):
    before = read()
    merged = merge_design(before, story, cases)
    if merged != before:
        save(before, merged)
        if read().get("root") != merged["root"]:
            return "agiletc_readback_mismatch"
    return "verified"


def _outline(node):
    return node["data"]["text"], [_outline(child) for child in node.get("children", [])]


def persisted_outline(case_id):
    url = f"{DEFAULT_CASE_PLATFORM_BASE_URL}/api/file/export?id={case_id}"
    limit = 8 * 1024 * 1024
    with urlopen(url, timeout=10) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("agiletc_export_too_large")
    with ZipFile(BytesIO(raw)) as archive:
        entry = archive.getinfo("content.xml")
        if entry.file_size > limit:
            raise ValueError("agiletc_export_too_large")
        xml = archive.read(entry)
    if b"<!DOCTYPE" in xml.upper():
        raise ValueError("invalid_agiletc_export")
    root = ElementTree.fromstring(xml).find("./sheet/topic")
    if root is None:
        raise ValueError("invalid_agiletc_export")

    def extract(topic):
        return topic.findtext("title", ""), [extract(child) for child in topic.findall("./children/topics/topic")]

    return extract(root)



def editor_patch(before, merged):
    old, new = before["root"], merged["root"]
    patch = []
    if old["data"]["text"] != new["data"]["text"]:
        patch.append({"op": "replace", "path": "/root/data/text", "value": new["data"]["text"]})
    old_children, new_children = old["children"], new["children"]
    index = next((i for i, pair in enumerate(zip(old_children, new_children)) if pair[0] != pair[1]), len(old_children))
    if index < len(new_children):
        patch.append({"op": "replace" if index < len(old_children) else "add",
                      "path": f"/root/children/{index}", "value": new_children[index]})
    return patch


def reviewed_text_patch(before, replacements):
    """Replace reviewed labels by stable node ID, never by repeated display text."""
    if not replacements:
        raise ValueError("agiletc_empty_correction")
    updated, seen, patches = copy.deepcopy(before), set(), []

    def visit(node, path):
        data = node["data"]
        key = data.get("id")
        if key in replacements:
            old, new = replacements[key]
            if (not key or key in seen or data.get("text") != old or not isinstance(new, str)
                    or not new.strip() or old == new or path == "/root"):
                raise ValueError("agiletc_content_conflict")
            seen.add(key)
            data["text"] = new
            patches.append({"op": "replace", "path": path + "/data/text", "value": new})
        for i, child in enumerate(node.get("children", [])):
            visit(child, f"{path}/children/{i}")

    visit(updated["root"], "/root")
    if seen != set(replacements):
        raise ValueError("agiletc_content_conflict")
    return updated, patches


class Editor:
    """Use the same open/edit/save events as the AgileTC brain-map editor."""

    def __init__(self, case_id, username):
        if type(case_id) is not int or case_id <= 0 or not re.fullmatch(r"[\w.@-]{1,80}", username, re.ASCII):
            raise ValueError("agiletc_editor_identity_unconfigured")
        self.url = SOCKET_URL + "?" + urlencode(dict(caseId=case_id, recordId="undefined", user=username))

    def _connect(self):
        import socketio

        opened = threading.Event()
        received = []
        socket = socketio.Client(reconnection=False, request_timeout=8)

        @socket.on("open_event")
        def on_open(data):
            received.append(json.loads(data["message"]))
            opened.set()

        try:
            socket.connect(self.url, transports=["websocket"])
            if not opened.wait(8):
                raise ValueError("agiletc_open_timeout")
            return socket, received[0]
        except Exception:
            socket.disconnect()
            raise

    def read(self):
        socket, document = self._connect()
        socket.disconnect()
        return document

    def save(self, before, merged, *, corrections=None, before_save=None):
        socket, latest = self._connect()
        try:
            if latest != before:
                raise ValueError("agiletc_concurrent_update")
            outcome = threading.Event()
            accepted = []
            socket.on("edit_ack_event", lambda data: (accepted.append(data), outcome.set()))
            socket.on("warning", lambda _: outcome.set())
            socket.on("edit_notify_event", lambda _: outcome.set())
            if corrections is None:
                patch = editor_patch(before, merged)
            else:
                checked, patch = reviewed_text_patch(before, corrections)
                if checked != merged:
                    raise ValueError("agiletc_content_conflict")
            value = dict(merged, base=str(int(before["base"]) + 1))
            if before_save:
                before_save()
            socket.emit("edit", dict(caseContent=json.dumps(value, ensure_ascii=False),
                                     patch=json.dumps(patch, ensure_ascii=False), caseVersion=value["base"]))
            if not outcome.wait(8) or not accepted:
                raise ValueError("agiletc_edit_unverified")
            # Re-read the version accepted by the collaboration service before requesting storage.
            stored = self.read()
            if stored.get("root") != merged["root"]:
                raise ValueError("agiletc_concurrent_update")
            socket.emit("save", dict(caseContent=json.dumps(stored, ensure_ascii=False), patch="", caseVersion=""))
            socket.sleep(0.7)
        finally:
            socket.disconnect()


def create_case_set(rule, requirement_url, title):
    """Create through the same AgileTC endpoint as its own case-list form."""
    _quick_label(rule)
    document = {
        "root": _node(requirement_url, title), "template": "default",
        "theme": "fresh-blue", "version": "1.4.43", "base": 0,
    }
    client = get_case_platform_client(DEFAULT_CASE_PLATFORM_BASE_URL, timeout=10)
    result = client.create_case_set({
        "creator": rule["username"], "productLineId": rule["product_line_id"],
        "caseType": 0, "caseContent": json.dumps(document, ensure_ascii=False), "title": title,
        "channel": 1, "bizId": rule["biz_id"], "requirementId": requirement_url,
        "description": "版本号：" + rule["version_label"],
    })
    identifier = str(result.get("data"))
    if str(result.get("code")) != "200" or not re.fullmatch(r"[1-9][0-9]{0,19}", identifier):
        raise ValueError("agiletc_create_unverified")
    return int(identifier)


def _verified_bound_case(rule, requirement_url):
    case_id = rule["case_id"]
    item = _case_detail(DEFAULT_CASE_PLATFORM_BASE_URL, str(case_id), timeout=8)
    if (item.get("id") != case_id or item.get("requirementId") != requirement_url
            or (rule.get("product_line_id") is not None and item.get("productLineId") != rule["product_line_id"])
            or not any(b.get("bizId") == rule["biz_id"] for b in item.get("biz", []))):
        raise ValueError("agiletc_scope_mismatch")
    if label := (_quick_label(rule) or (rule.get('verified_business') and rule['version_label'])):
        # A matching requirement URL alone cannot authorize replacing another release's map.
        text = item.get("description")
        lines = text.splitlines() if isinstance(text, str) else []
        if (not lines or lines[0] != "版本号：" + label
                or any(re.match(r"\s*版本号\s*[:：]", line) for line in lines[1:])):
            raise ValueError("agiletc_scope_mismatch")
    return item


def verify_review_cases(rule, requirement_url, story, cases):
    item = _verified_bound_case(rule, requirement_url)
    return _matches_export(item, rule, story, cases)


def readback_bound_case(rule, requirement_url, story, cases):
    """Verify an existing submission without replaying a create, edit or save."""
    item = _verified_bound_case(rule, requirement_url)
    if not _matches_export(item, rule, story, cases):
        return None
    return f"{DEFAULT_CASE_PLATFORM_BASE_URL}/caseManager/{item['productLineId']}/{rule['case_id']}/undefined/0"


def _matches_precondition_export(expected, saved, story, cases, editor):
    """Only allow XMind's LF-to-space projection of generated preconditions.

    Rebuild the exact managed branch, preserving every other node, then
    require a fresh byte-for-byte text/tree match in the collaboration copy.
    """
    if not any('\n' in case['precondition'] for case in cases):
        return False
    empty = dict(base=0, root=_node('export', ''))
    def branch(entries):
        return _outline(merge_design(empty, story, entries)['root'])[1][0]
    original = branch(cases)
    if expected[1].count(original) != 1:
        return False
    projected = list(expected[1])
    projected[projected.index(original)] = branch([
        dict(case, precondition=case['precondition'].replace('\n', ' ')) for case in cases])
    if saved != (expected[0], projected):
        return False
    return _outline(editor.read()['root']) == expected


def _matches_export(item, rule, story, cases):
    draft = merge_design({'base': 0, 'root': _node('review', item.get('name') or '测试用例')}, story, cases)
    _, expected = _outline(draft['root'])
    root, saved = persisted_outline(rule['case_id'])
    generated_titles = {title for title, _ in expected}
    if rule.get("root_title") and root != rule["root_title"].strip():
        return False
    indices = [i for i, topic in enumerate(saved) if topic[0] in generated_titles]
    if [saved[i] for i in indices] == expected:
        return True
    if len(indices) != 1 or not rule.get('username') or not any('\n' in c['precondition'] for c in cases):
        return False
    original = list(saved)
    original[indices[0]] = expected[0]
    return _matches_precondition_export((root, original), (root, saved), story, cases,
                                         Editor(rule['case_id'], rule['username']))


def sync_bound_case(rule, requirement_url, story, cases, *, before_save=None):
    item = _verified_bound_case(rule, requirement_url)
    case_id = rule["case_id"]
    editor = Editor(case_id, rule["username"])
    before = editor.read()
    merged = merge_design(before, story, cases, title=rule.get("root_title"))
    expected = _outline(merged["root"])
    if before != merged:
        editor.save(before, merged, **({"before_save": before_save} if before_save else {}))
    elif before_save:
        # No editor mutation is necessary. Future retries must still verify this exact export.
        before_save()
    # The editor acknowledgement can precede the durable XMind export.
    # Recheck the persisted artifact without replaying the save.
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        saved = persisted_outline(case_id)
        if saved == expected or _matches_precondition_export(expected, saved, story, cases, editor):
            if rule.get("verified_business") or _quick_label(rule):
                _verified_bound_case(rule, requirement_url)
            return f"{DEFAULT_CASE_PLATFORM_BASE_URL}/caseManager/{item['productLineId']}/{case_id}/undefined/0"
    raise ValueError("agiletc_persisted_readback_mismatch")

def correct_bound_text(rule, requirement_url, original, replacements):
    """Correct only approved nodes, verifying both collaboration and persisted export."""
    expected, _ = reviewed_text_patch(original, replacements)
    _verified_bound_case(rule, requirement_url)
    editor = Editor(rule["case_id"], rule["username"])
    live = editor.read()
    if persisted_outline(rule["case_id"]) != _outline(live["root"]):
        raise ValueError("agiletc_persisted_readback_mismatch")
    if live["root"] == expected["root"]:
        return live
    if live != original:
        raise ValueError("agiletc_concurrent_update")
    _verified_bound_case(rule, requirement_url)
    editor.save(original, expected, corrections=replacements)
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        stored = editor.read()
        if stored["root"] != expected["root"]:
            raise ValueError("agiletc_concurrent_update")
        if persisted_outline(rule["case_id"]) == _outline(expected["root"]):
            _verified_bound_case(rule, requirement_url)
            return stored
    raise ValueError("agiletc_persisted_readback_mismatch")
