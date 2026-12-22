"""Reviewed mobile QA scenarios. No device selection, network or execution here.

These are portable, independently launched source cases. The build integration
validates them, freezes a plan and gates further execution on its first result.
"""
import yaml

from .ui_case_draft_contract import SHORT_TIMEOUT_MS

_APP = "com.kfb.model"
_MEDAL = "7170091271"
_DRESS = "7170255146"
_MODELS = {"EPONE": "dressone", "EP7": "dressseven"}
_PLATFORMS = ("android", "ios")


def catalog() -> list[dict]:
    """Return new, presentation-only metadata. Never accept executable input from the client."""
    return [
        dict(story_id=_MEDAL, title="展示优化、新增去炫耀", models=[], platforms=list(_PLATFORMS),
             summary="从已获得的月挑战勋章打开分享，核对海报、关闭、保存提示和微信分享预览。",
             prerequisites=[
                 "QA 账号已获得月挑战勋章。保存会把海报写入本机相册，需要已有照片写入权限。",
                 "微信已安装并登录。仅查看好友预览和朋友圈预填，不选择联系人、不发送或发表。",
             ],
             differences=[
                 "原设计「分享勋章成就」「保存图片」「微信」「取消」，当前页面为「分享」「保存至相册」「微信好友」和左上角 × 关闭。",
                 "按当前页面核对操作结果，原设计差异仍需确认。保存成功提示不代表已检查相册原图。",
             ]),
        dict(story_id=_DRESS, title="机器装扮模块", models=list(_MODELS), platforms=list(_PLATFORMS),
             summary="从当前设备配图下的「机器装扮」进入，检查双列卡片，再返回核对原机型。",
             prerequisites=[
                 "请先核对 QA 账号已绑定并选中本次型号。设备缺失、型号不符或无法辨认时停止，不会代选设备。",
             ],
             differences=["按当前设备页的「机器装扮」入口核对，不走更多设置。"]),
    ]


def _wait(condition):
    return {"aiWaitFor": condition, "timeout": SHORT_TIMEOUT_MS}


def _case(case_id, title, steps, expected):
    task = {"name": title, "flow": [*steps, {"aiAssert": expected}]}
    source = yaml.safe_dump({"android": {}, "tasks": [task]}, allow_unicode=True, sort_keys=False, width=65535)
    return dict(id=case_id, title=title, expected=expected, yaml_content=source)


def _mine(platform):
    # A system permission dialog or an unknown overlay must never be dismissed as an ad.
    # Both clients may show the campaign *after* the first fully drawn home
    # frame. A tap outside it only dismisses the modal, so check and enter
    # the profile again once the navigation bar is unobstructed.
    close = "圆形叉号" if platform == "ios" else "白色圆形叉号"
    return [
        {"launch": _APP},
        _wait("智小白3D底部有「我的」。页面无遮挡，或仅有「寻找关注科技教育的你」活动和下方圆形叉号。没有系统询问"),
        {"aiTap": f"仅点「寻找关注科技教育的你」活动正下方的{close}关闭。页面完全无遮挡时只点底部最右侧「我的」"},
        _wait("智小白3D底部导航可见「创作」和最右侧「我的」，没有弹窗遮挡"),
        {"aiTap": "底部导航最右侧的「我的」"},
    ]


def _dress(platform, model):
    # Separate the equipment prerequisite from a missing business entry. A
    # different device or a model listed but not selected is never a pass.
    # The app combines model and serial in one label and truncates the
    # serial on small screens. Confirm the model segment and its controls.
    features = {"EPONE": "「更换耗材」和「调平」", "EP7": "「耗材颜色」和「自检校准」"}
    selected = (f"「当前设备」页顶部当前选中设备显示「{model}-」后接字母数字编号。"
                f"第一个短横线前的完整型号为 {model}，编号末尾允许显示省略号。"
                f"下方功能区同时有{features[model]}。不接受其他型号、仅部分字符相同、仅昵称或列表中的其他设备")
    steps = [
        *_mine(platform),
        _wait("个人页有可点击的「我的设备」入口"),
        {"aiTap": "个人页「我的设备」"},
        _wait("当前设备页面已加载，能看到设备名称及配图，或明确提示还没有绑定设备"),
        {"aiAssert": "测试前提必须满足。" + selected + "。未绑定或型号不明即停止"},
        _wait(f"「当前设备」页所选型号仍为 {model}，配图下方有衣服图标和「机器装扮」入口"),
        {"aiTap": f"所选 {model} 配图下方带衣服图标的「机器装扮」文字入口"},
        _wait("装扮列表标题及两列装饰卡片已经加载"),
        {"aiAssert": "页面标题为「机器装扮」或「设备装扮」，左上角有返回箭头。双列列表左右各至少有一张完整卡片，"
                     "每张均有装饰图、非空模型名称、作者和数字形式的打印数"},
        _wait("装扮列表标题栏左上角有返回箭头"),
        {"aiTap": "装扮列表标题栏左上角的返回箭头"},
        _wait("已退出列表，回到「当前设备」页"),
    ]
    return _case(_MODELS[model], f"机器装扮 · {model} 列表与返回", steps,
                 selected + "。设备配图下方仍有「机器装扮」入口，装扮列表已收起")


def _medal_home(platform):
    # Midscene cold-launches again after the Runner preflight. The two
    # campaigns reuse a close control. Each can be dismissed only in its own
    # step. An unknown dialog or an unchanged first dialog must block entry.
    launch, _, _, clear, profile = _mine(platform)
    start = [launch]
    for name, label in (("圣诞打印季 赢好礼", "圣诞"), ("寻找关注科技教育的你", "科技教育")):
        start.append(_wait(f"智小白3D底部有「我的」，没有系统询问。页面完全无遮挡，或仅有「{name}」活动弹窗，活动下方有独立圆形叉号。其他遮挡均不满足"))
        start.append({"aiTap": f"仅点{label}活动弹窗正下方、主按钮外侧独立的白色圆形叉号关闭。页面完全无遮挡时只点底部最右侧「我的」"})
    return [*start, clear, profile]


def _medal(platform):
    panel = [
        *_medal_home(platform),
        _wait("头像下方浅橙色横条可见「勋章挑战进行中」及右侧的「去看看」"),
        {"aiTap": "头像下方浅橙色横条中紧邻「勋章挑战进行中」右侧的「去看看」"},
        _wait("「我的勋章」页有「已获得勋章」与「成长成就」分类"),
        {"aiTap": "已获得勋章区域内的「成长成就」"},
        _wait("「成长成就」已选中，已获得勋章区域内有已点亮的彩色月挑战勋章，非灰色锁定状态"),
        {"aiTap": "「已获得勋章」下「成长成就」分类第一枚彩色月挑战勋章的图标"},
        _wait("已获得的月挑战勋章详情页同时可见勋章图案、名称和「炫一下」"),
        {"aiTap": "勋章详情页的「炫一下」按钮"},
        _wait("「分享」面板有勋章海报、「微信好友」「朋友圈」「保存至相册」和左上角 × 关闭按钮"),
    ]
    details = "回到原月挑战勋章详情页，勋章图案、名称及「炫一下」可见，分享面板已消失"
    # Capture the transient success toast in a wait, then verify the persistent
    # postcondition. A second screenshot will often no longer contain the toast.
    return [
        _case("medal4", "月挑战勋章分享海报与关闭", [
            *panel,
            {"aiAssert": "月挑战勋章海报完整可见，含勋章图案、标题、打印个数、头像昵称、获得日期和二维码"},
            _wait("「分享」面板左上角有 × 关闭按钮"),
            {"aiTap": "「分享」面板左上角的 × 关闭按钮"},
            _wait(details),
        ], details),
        _case("save", "勋章保存至相册 · 保存成功提示与详情返回", [
            *panel,
            {"aiTap": "「分享」面板内的「保存至相册」"},
            _wait("勋章详情或分享页明确出现「保存成功」提示。仅有保存入口、照片权限询问、拒绝或保存失败均不满足"),
        ], details + "。没有照片权限询问或保存失败提示"),
        _case("wechat", "微信好友 · 勋章图片预览", [
            *panel,
            {"aiTap": "「分享」面板内的「微信好友」图标"},
            _wait("微信好友分享页已打开，出现图片预览或联系人列表"),
        ], "微信好友分享预览页清楚显示本次勋章海报图片。仅有联系人列表、登录、授权或调起失败不能通过"),
        _case("moments", "朋友圈 · 勋章图片预填", [
            *panel,
            {"aiTap": "「分享」面板内的「朋友圈」图标"},
            _wait("微信朋友圈编辑页已打开，出现图片缩略图和编辑区"),
        ], "微信朋友圈编辑页仅预填一张本次勋章海报，图片与配文编辑区清晰可见。登录、授权或调起失败不能通过"),
    ]


def cases_for(story_id: str, platform: str, model: str = "") -> list[dict]:
    """Build only explicitly supported combinations. Do not infer a model or target."""
    if platform not in _PLATFORMS:
        raise ValueError("请选择 Android 或 iOS 手机")
    if story_id == _MEDAL and model == "":
        return _medal(platform)
    if story_id == _DRESS:
        if not isinstance(model, str) or model not in _MODELS:
            raise ValueError("机器装扮需要预先选中 EPONE 或 EP7，缺少对应型号时无法执行")
        return [_dress(platform, model)]
    raise ValueError("需求与所选机型未配置对应的专项用例")
