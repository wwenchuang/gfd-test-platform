"""Reconcile the story and workflow projections of Feishu design links."""

from .requirement_qa_report import QA_NAMES


def _read(rows, key, *, node=False):
    if not isinstance(rows, list) or not all(isinstance(field, dict) for field in rows):
        raise ValueError('case_link_unverified')
    matches = [field for field in rows if field.get('field_key') == key]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError('case_link_ambiguous')
    field = matches[0]
    if 'field_value' not in field or field.get('field_type_key', None if node else 'link') != 'link':
        raise ValueError('case_link_unverified')
    value = field['field_value']
    if value is None or value == '':
        return ''
    if isinstance(value, dict) and set(value) <= {'link', 'text'} and isinstance(value.get('text', ''), str):
        label = value.get('text', '').strip()
        value = value.get('link')
        if '://' in label and label != value:
            raise ValueError('case_link_inconsistent')
    if not isinstance(value, str) or not value.strip():
        raise ValueError('case_link_unverified')
    return value


def values(item, keys):
    """An omitted key is unknown. Only the design node can supply a missing story field."""
    if not keys or len(set(keys)) != len(keys):
        raise ValueError('case_link_ambiguous')
    workflow = item.get('workflow_infos', {})
    nodes = workflow.get('workflow_nodes', []) if isinstance(workflow, dict) else None
    if not isinstance(nodes, list) or not all(isinstance(n, dict) for n in nodes):
        raise ValueError('case_link_unverified')
    design = [n for n in nodes if n.get('name') == '测试用例设计']
    result = {}
    for key in keys:
        value = _read(item.get('fields'), key)
        mirrors = []
        for node in nodes:
            if node.get('fields') is None:
                continue
            seen = _read(node['fields'], key, node=True)
            if seen is None:
                continue
            if node.get('name') == '测试用例设计':
                if len(design) != 1 or not node.get('id'):
                    raise ValueError('case_link_ambiguous')
                if value is None:
                    value = seen
            elif ''.join(str(node.get('name', '')).lower().split()) not in QA_NAMES:
                raise ValueError('case_link_ambiguous')
            mirrors.append(seen)
        if any(seen != value for seen in mirrors):
            raise ValueError('case_link_inconsistent')
        result[key] = value
    return result


def missing(item, keys, url):
    current = values(item, keys)
    if any(value and value != url for value in current.values()):
        raise ValueError('case_link_different')
    if None in current.values():
        raise ValueError('case_link_unverified')
    return [key for key, value in current.items() if not value]
