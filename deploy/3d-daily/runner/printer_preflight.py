"""Explicit idle preflight for the already bound daily EP3. No fallback printer."""

TARGET = 'EP3-9888E0094F2A'


def choice(rows):
    """Use full labels from the bound-device list, never a cropped card or a partial MAC."""
    if any(s in ('解绑','绑定设备','开始打印','确认打印','删除设备','设为默认','确定','取消') for s, _, _ in rows):
        return None
    if sum(s == '我的设备' and y < .15 for s, _, y in rows) != 1:
        return None
    if sum(s == '添加设备' and y > .8 for s, _, y in rows) != 1:
        return None
    matches = [r for r in rows if '9888E0094F2A' in r[0]]
    if len(matches) != 1:
        return None
    label, left, top = matches[0]
    if label != TARGET or not (.12 < left < .7 and .1 < top < .82):
        return None
    states = [s for s, x, y in rows if .1 < x < .7 and .01 < y - top < .065
              and s.strip('•·● ') in ('空闲', '离线', '打印中', '异常')]
    if len(states) != 1 or states[0].strip('•·● ') != '空闲':
        return None
    actions = [(s, x, y) for s, x, y in rows if s in ('换这台','当前设备') and
               .72 < x < .98 and -.03 < y - top < .045]
    if len(actions) != 1:
        return None
    label, x, y = actions[0]
    return ('current' if label == '当前设备' else 'select', x, y)


def seek(read, swipe, sleep):
    """Scroll by visible rows alone. A swipe never authorizes a tap."""
    seen = set()
    for _ in range(6):
        rows = read()
        if any('9888E0094F2A' in s for s,x,y in rows if .105 < y < .82):
            return choice(rows)
        if not (sum(s == '我的设备' and y < .15 for s,x,y in rows) == 1 and
                sum(s == '添加设备' and y > .8 for s,x,y in rows) == 1):
            return None
        labels = sorted((y,s,x) for s,x,y in rows if '-' in s and len(s) >= 7
                        and .16 < y < .81 and .22 < x < .68)
        stamp = tuple(s for y,s,x in labels)
        if not 3 <= len(labels) <= 7 or stamp in seen:
            return None
        if any(not .085 < b[0]-a[0] < .15 for a,b in zip(labels,labels[1:])):
            return None
        seen.add(stamp)
        end, _, _ = labels[1]
        start, _, middle = labels[-1]
        swipe(middle,start,end)
        sleep(1)
    return None


def select_verified(read, tap, clock, *, allow_selection=False):
    first = choice(read())
    if not first:
        return 'unverified'
    start = clock()
    second = choice(read())
    if not second or first[0] != second[0] or clock() - start > 4.2:
        return 'unverified'
    if sum(abs(a-b) for a,b in zip(first[1:],second[1:])) > .01:
        return 'unverified'
    if first[0] == 'current' or not allow_selection:
        return 'current' if first[0] == 'current' else 'needs_selection'
    tap(*second[1:])
    return 'pending_readback'
