"""Read the page's release marker from the active Android or iOS WebView."""
import json
import re


_MARKER = re.compile(r'QA H5 (qa|h5_pre) ([A-Za-z0-9_-]{1,64}) ([A-Za-z0-9_.-]{1,80})')
_WEB_VIEWS = {'android.webkit.WebView', 'XCUIElementTypeWebView'}


def verify_page(root, release):
    expected = tuple(release[k] for k in ('environment', 'module', 'revision'))
    observed = set()
    for webview in root.iter():
        if (webview.get('class') or webview.get('type') or webview.tag) not in _WEB_VIEWS:
            continue
        for element in webview.iter():
            for field in ('text', 'content-desc', 'label', 'value', 'name'):
                if match := _MARKER.fullmatch((element.get(field) or '').strip()):
                    observed.add(match.groups())
    if observed != {expected}:
        raise ValueError('h5_page_revision_unverified')
    return dict(zip(('environment', 'module', 'revision'), expected))


def attach_result(job, result, device):
    release = job.get('h5_retest')
    if not release or result['status'] != 'passed':
        return result
    try:
        proof = verify_page(device.source(), release)
    except (OSError, ValueError, RuntimeError) as error:
        return dict(result, status='failed', stderr='H5 页面版本核验未通过：' + type(error).__name__)
    proof.update(job_id=job['job_id'], device_id=job['device_id'])
    return dict(result, stdout='QA_H5_VERSION '+json.dumps(proof)+'\n'+(result.get('stdout') or ''))
