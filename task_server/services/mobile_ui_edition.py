"""Identify the mobile UI variant from explicit evidence, never from resolution."""
import re
import unicodedata

PHONE = '手机版'
TABLET = 'HD 平板版'
APP_EDITIONS = {
    'com.kfb.model': PHONE, 'com.kfb.3d': PHONE,
    'com.kfb.model.hd': TABLET, 'com.kfb.3dhd': TABLET,
}
FIGMA_EDITIONS = {
    'mTqhy1AQBFFZiELl01ww8b': TABLET,
    '2jTQVOVDORiU3yQlQQBsoJ': PHONE,
}
_PHONE = re.compile(r'手机(?!号|验证码|短信|码)|(?<![a-z])i?phone(?![a-z])')
_TABLET = re.compile(r'平板|(?<![a-z])(?:ipad|pad|tablet|hd|3dhd)(?![a-z])')
# In a paired label APP denotes phone. In ordinary copy (智小白APP) it is shared.
_PAIR = re.compile(r'(?<![a-z])app(?:版|端)?\s*[、,/+&和与及|]+\s*(?:i?pad|平板|hd)(?![a-z])'
                   r'|(?<![a-z])(?:i?pad|平板|hd)(?:版|端)?\s*[、,/+&和与及|]+\s*app(?![a-z])')


def editions_in_text(value):
    text = unicodedata.normalize('NFKC', str(value or '')).lower()
    if _PAIR.search(text):
        return {PHONE, TABLET}
    editions = set()
    if _PHONE.search(text):
        editions.add(PHONE)
    if _TABLET.search(text):
        editions.add(TABLET)
    return editions


def edition_from_text(value):
    editions = editions_in_text(value)
    return next(iter(editions)) if len(editions) == 1 else None


def design_edition(file_key):
    return FIGMA_EDITIONS.get(file_key)


def device_edition(model):
    """Hardware can veto a mismatched launch, but cannot identify which app ran."""
    name = str(model or '').lower()
    if name.startswith(('ipad', 'magicpad', 'honor magicpad', '荣耀magicpad')):
        return TABLET
    if name.startswith('iphone'):
        return PHONE
    return edition_from_text(name)
