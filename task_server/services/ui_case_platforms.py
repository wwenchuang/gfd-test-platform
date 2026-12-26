"""Published phone variants. A shared case keeps its ID on both platforms."""
import json
from pathlib import Path


def _bindings(published):
    """Keep a released shared script available when adding a dedicated iOS revision."""
    primary, origins = {}, {}
    for original, value in published.items():
        variants = value if isinstance(value, list) else [value]
        if not variants or (isinstance(value, list) and variants[0] != original):
            raise ValueError('invalid shared baseline')
        primary[original] = variants[0]
        for variant in variants:
            if variant is None or variant == original:
                continue
            if not isinstance(variant, str) or not variant or variant in published or variant in origins:
                raise ValueError('conflicting iOS baseline')
            origins[variant] = original
    return primary, origins


_COUNTERPARTS, _IOS_ORIGINS = _bindings(json.loads((Path(__file__).resolve().parents[2] /
                            'deploy/3d-daily/ios-counterparts.json').read_text(encoding='utf-8')))


def platform_binding(asset):
    """Return supported platforms and the original release-flow identifier."""
    case_id = asset['case_id']
    if asset.get('app_package') == 'com.kfb.model':
        if case_id in _IOS_ORIGINS:
            return ('ios',), _IOS_ORIGINS[case_id]
        if case_id in _COUNTERPARTS:
            return (('android', 'ios') if _COUNTERPARTS[case_id] == case_id else ('android',)), case_id
        if case_id.startswith('ZXB_IOS_'):
            return ('ios',), case_id
    platform = asset.get('platform')
    if platform in ('android', 'ios'):
        return (platform,), case_id
    # Older assets without a platform rely on the target compiler.
    return (('android', 'ios') if not platform else ()), case_id
