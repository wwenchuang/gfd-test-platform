"""Measure a real Android page transition using display PTS and verified content anchors."""

import io
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageStat

PACKAGE = "com.kfb.model"
TABS = ("首页", "成长", "创作", "广场", "我的")
# Each label identifies visible business content. Navigation controls, spinners and
# page titles alone cannot establish that the destination has rendered.
CONTENT = {
    "首页": ("益智拼图", "掐丝珐琅"),
    "成长": ("教材同步学", "建模大冒险"),
    "创作": ("一起创造吧", "更多创作方式"),
    "广场": ("精选", "测试内容", "新增模型"),
    "我的": ("耗材商城", "打印记录"),
    "印章": ("单章DIY", "创意展台"),
    "掐丝珐琅": ("挂件", "书签", "吧唧"),
    "打印记录": ("重新编辑", "暂无打印记录", "暂无记录"),
    "我的设备": ("自检校准", "耗材颜色"),
    "设备列表": ("切换", "添加设备"),
    "我的成长": ("我的能力", "探索力"),
    "成长报告": ("本周成长经验", "我的成长足迹"),
    "我的勋章": ("勋章挑战", "成长成就"),
    "主题专区": ("法学",),
    "Steam课程": ("立即学习", "商业与玩法", "能源与守护"),
    "印章生成3D预览图": ("你的印章已生成", "制作完成"),
}
ENTRY = {
    "印章": "印章",
    "掐丝珐琅": "掐丝珐琅",
    "打印记录": "打印记录",
    "我的设备": "我的设备",
    "我的成长": "我的成长",
    "成长报告": "成长报告",
    "我的勋章": "去看看",
    "主题专区": "查看全部",
}


class Unmeasurable(RuntimeError):
    pass


def run(command, **kwargs):
    return subprocess.run(
        command,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=kwargs.pop("timeout", 18),
        **kwargs
    ).stdout


def normalized(text):
    return re.sub(r"[\s＞>：:、·•^〉]", "", text).casefold()


def find(rows, label, min_y=0, max_y=1):
    for row in rows:
        x1, y1, x2, y2 = row["bounds"]
        if (
            normalized(label) in normalized(row["text"])
            and min_y <= (y1 + y2) / 2 <= max_y
        ):
            return row
    return None


def position(row):
    l, t, r, b = row["bounds"]
    return (l + r) / 2, (t + b) / 2


def read_ocr(data):
    helper = Path(__file__).with_name("mobile_loading_ocr")
    if not helper.is_file():
        source = helper.with_suffix(".swift")
        if not source.is_file():
            raise Unmeasurable("缺少页面识别组件 mobile_loading_ocr")
        import hashlib

        cache = Path(tempfile.gettempdir()) / (
            "midscene-loading-ocr-" + str(os.getuid())
        )
        cache.mkdir(mode=0o700, exist_ok=True)
        helper = cache / hashlib.sha256(source.read_bytes()).hexdigest()[:16]
        if not helper.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                built = Path(tmp) / "ocr"
                run(["swiftc", "-O", str(source), "-o", str(built)], timeout=60)
                os.replace(built, helper)
    with tempfile.NamedTemporaryFile(suffix=".png") as screenshot:
        screenshot.write(data)
        screenshot.flush()
        return json.loads(run([str(helper), screenshot.name]))


class Phone:
    def __init__(self, serial, adb_bin):
        if not serial or not re.fullmatch(r"[a-zA-Z0-9.:_-]+", serial):
            raise Unmeasurable("必须指定 Android 手机")
        self.adb = [
            adb_bin
            or os.environ.get("ADB_BIN")
            or shutil.which("adb")
            or str(Path.home() / "Applications/Sonic/runtime/plugins/adb"),
            "-s",
            serial,
        ]
        self.serial = serial
        size = run(self.adb + ["shell", "wm", "size"]).decode()
        sizes = re.findall(r"(\d+)x(\d+)", size)
        if not sizes:
            raise Unmeasurable("无法读取目标手机分辨率")
        self.width, self.height = map(int, sizes[-1])

    def screen(self):
        return run(self.adb + ["exec-out", "screencap", "-p"])

    def source(self):
        return read_ocr(self.screen())

    def tap_args(self, point):
        return [
            "input",
            "tap",
            str(int(point[0] * self.width)),
            str(int(point[1] * self.height)),
        ]

    def tap(self, point):
        run(self.adb + ["shell"] + self.tap_args(point))
        time.sleep(0.55)

    def entry(self, rows, label):
        tab = label in TABS
        found = find(rows, label, 0.93 if tab else 0, 1 if tab else 0.99)
        if not found:
            raise Unmeasurable("未找到已核对的入口「" + label + "」")
        return position(found)

    def main_tabs(self):
        for _ in range(7):
            rows = self.source()
            if sum(bool(find(rows, tab, 0.93)) for tab in TABS) >= 3:
                return rows
            current = run(
                self.adb + ["shell", "dumpsys", "activity", "activities"]
            ).decode(errors="replace")
            front = re.search(r"topResumedActivity=[^\n]+", current)
            if not front or PACKAGE not in front.group():
                if front and "launcher" in front.group().lower():
                    run(
                        self.adb
                        + [
                            "shell",
                            "am",
                            "start",
                            "-n",
                            PACKAGE + "/.splash.SplashActivity",
                        ]
                    )
                    time.sleep(1.3)
                    continue
                raise Unmeasurable("智小白未在前台")
            if any(
                find(rows, word)
                for word in ("立即打印", "正在打印", "放弃编辑", "退出编辑", "确定退出")
            ):
                raise Unmeasurable("当前页面有待确认的打印或编辑流程")
            run(self.adb + ["shell", "input", "keyevent", "4"])
            time.sleep(0.45)
        raise Unmeasurable("未返回可核对的底部导航")

    def go_tab(self, rows, tab):
        if not any(find(rows, anchor, 0, 0.92) for anchor in CONTENT[tab]):
            self.tap(self.entry(rows, tab))
        rows = self.source()
        if not any(find(rows, anchor, 0, 0.92) for anchor in CONTENT[tab]):
            raise Unmeasurable("无法核对来源页「" + tab + "」")
        return rows

    def follow(self, rows, entry):
        self.tap(self.entry(rows, entry))
        return self.source()

    def prepare(self, page):
        rows = self.main_tabs()
        if page in TABS:
            rows = self.go_tab(rows, "我的" if page == "首页" else "首页")
            return self.entry(rows, page)
        if page in (
            "我的成长",
            "成长报告",
            "打印记录",
            "我的设备",
            "设备列表",
            "我的勋章",
        ):
            rows = self.go_tab(rows, "我的")
        elif page == "Steam课程":
            rows = self.go_tab(rows, "成长")
        else:
            rows = self.go_tab(rows, "首页")
        if page == "成长报告":
            rows = self.follow(rows, "我的成长")
        if page == "设备列表":
            rows = self.follow(rows, "我的设备")
            if not find(rows, "当前设备", 0, 0.1) or not find(rows, "自检校准"):
                raise Unmeasurable("未定位当前设备切换下拉框")
            # The arrow is immediately right of the truncated current device name.
            name = next(
                (
                    r
                    for r in rows
                    if 0.1 < position(r)[1] < 0.16
                    and re.match(r"[A-Z]{2}.+[-－]", r["text"])
                ),
                None,
            )
            if name is None:
                raise Unmeasurable("找不到当前设备名旁的下拉入口")
            return min(name["bounds"][2] + 0.055, 0.67), position(name)[1]
        if page == "Steam课程":
            row = find(rows, "进入课程", 0.7, 0.84)
            if not find(rows, "科创乐园") or not row:
                raise Unmeasurable("成长页未定位科创乐园入口")
            return position(row)
        if page == "印章生成3D预览图":
            return self.prepare_preview(rows)
        return self.entry(rows, ENTRY[page])

    def prepare_preview(self, rows):
        rows = self.follow(rows, "印章")
        rows = self.follow(rows, "立即定制")
        rows = self.follow(rows, "猪")
        rows = self.follow(rows, "盖印效果")
        rows = self.follow(rows, "试盖效果")
        rows = self.follow(rows, "选择把手")
        rows = self.follow(rows, "牛")
        return self.entry(rows, "下一步完成")

    def clock_ms(self):
        reply = run(
            self.adb + ["shell", "dumpsys power | grep 'mLastWakeTime='"]
        ).decode()
        match = re.search(r"mLastWakeTime=(\d+) \((\d+) ms ago\)", reply)
        if not match:
            raise Unmeasurable("无法读取截图的设备单调时钟")
        return int(match[1]) + int(match[2]) + 1

    def timed_tap(self, point):
        # PowerManager reports uptimeMillis, the CLOCK_MONOTONIC timebase of
        # SurfaceFlinger video timestamps, including on devices that have slept.
        clock = "dumpsys power | grep 'mLastWakeTime='"
        script = clock + "; " + " ".join(self.tap_args(point)) + " && " + clock
        lines = run(self.adb + ["shell", script]).decode()
        times = [
            int(a) + int(b)
            for a, b in re.findall(r"mLastWakeTime=(\d+) \((\d+) ms ago\)", lines)
        ]
        if len(times) != 2 or not 0 <= times[1] - times[0] < 500:
            raise Unmeasurable("未取得触控前后设备单调时钟区间")
        return times[0] - 1, times[1] + 1


def server_binary():
    candidates = [Path(p) for p in [os.environ.get("MIDSCENE_SCRCPY_SERVER", "")] if p]
    candidates += [
        Path.home() / p
        for p in (
            "Applications/MidsceneAndroid/node_modules/@midscene/android/bin/scrcpy-server",
            "Applications/MidsceneIOS/node_modules/@midscene/android/bin/scrcpy-server",
            "node_modules/@midscene/android/bin/scrcpy-server",
        )
    ]
    for binary in candidates:
        version = binary.with_suffix(".version")
        if binary.is_file() and version.is_file():
            return binary, version.read_text().strip().lstrip("v")
    raise Unmeasurable("未找到当前 Midscene Android 的 scrcpy-server 与版本文件")


class Capture:
    def __init__(self, phone, folder):
        self.adb = phone.adb
        self.folder = folder
        self.pts = []
        self.error = None
        self.stop = threading.Event()
        self.port = self.proc = self.sock = self.thread = None
        self.ident = uuid.uuid4().hex[:7].rjust(8, "0")
        self.remote = "/data/local/tmp/midscene-loading-" + self.ident + ".jar"

    def __enter__(self):
        try:
            binary, version = server_binary()
            run(self.adb + ["push", str(binary), self.remote])
            self.port = (
                run(
                    self.adb
                    + ["forward", "tcp:0", "localabstract:scrcpy_" + self.ident]
                )
                .decode()
                .strip()
            )
            self.proc = subprocess.Popen(
                self.adb
                + [
                    "shell",
                    "CLASSPATH=" + self.remote,
                    "app_process",
                    "/",
                    "com.genymobile.scrcpy.Server",
                    version,
                    "scid=" + self.ident,
                    "audio=false",
                    "control=false",
                    "tunnel_forward=true",
                    "send_dummy_byte=false",
                    "send_device_meta=false",
                    "send_codec_meta=false",
                    "max_size=960",
                    "max_fps=30",
                    "video_bit_rate=3000000",
                    "video_codec_options=repeat-previous-frame-after:long=33333",
                    "cleanup=false",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.85)
            self.sock = socket.create_connection(
                ("127.0.0.1", int(self.port)), timeout=5
            )
            self.thread = threading.Thread(target=self.receive, daemon=True)
            self.thread.start()
            end = time.monotonic() + 5
            while not self.pts and not self.error and time.monotonic() < end:
                time.sleep(0.03)
            if not self.pts:
                raise Unmeasurable("未取得触控前的真实编码帧")
            return self
        except Exception:
            self.close()
            raise

    def receive(self):
        try:
            with self.sock.makefile("rb") as stream, (self.folder / "raw.h264").open(
                "wb"
            ) as output:
                while not self.stop.is_set():
                    header = stream.read(12)
                    if len(header) != 12:
                        raise ValueError("视频包头不完整")
                    pts, length = struct.unpack(">QI", header)
                    if not 0 < length < 16 * 1024 * 1024:
                        raise ValueError("视频包大小异常")
                    data = stream.read(length)
                    if len(data) != length:
                        raise ValueError("视频包不完整")
                    output.write(data)
                    if not pts >> 63:
                        self.pts.append((pts & ((1 << 62) - 1)) / 1000)
        except (OSError, ValueError) as exc:
            if not self.stop.is_set():
                self.error = str(exc)

    def close(self):
        self.stop.set()
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
        if self.thread:
            self.thread.join(3)
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        if self.port:
            run(self.adb + ["forward", "--remove", "tcp:" + self.port])
        run(self.adb + ["shell", "rm", "-f", self.remote])

    def __exit__(self, *args):
        self.close()


def flask_references():
    ref = Image.open(Path(__file__).with_name("mobile_loading_flask.png")).convert(
        "RGB"
    )
    result = []
    for width in (23, 27, 31):
        target = ref.resize(
            (width, round(width * ref.height / ref.width)), Image.Resampling.LANCZOS
        )
        mask = Image.new("L", target.size)
        mask.putdata([255 if b - r > 50 else 0 for r, g, b in target.getdata()])
        result.append((target, mask))
    return result


def flask_position(frame, references):
    thumb = frame.resize(
        (152, round(152 * frame.height / frame.width)), Image.Resampling.BILINEAR
    )
    for target, mask in references:
        left = (thumb.width - target.width) // 2
        for top in range(round(thumb.height * 0.34), round(thumb.height * 0.55), 2):
            # Fast rejection before masked pixel comparisons.
            r, g, b = thumb.getpixel((76, top + round(target.height * 0.7)))
            if b - r < 65 or b < 110:
                continue
            box = (left, top, left + target.width, top + target.height)
            diff = ImageChops.difference(thumb.crop(box), target)
            if (
                max(ImageStat.Stat(diff, mask).mean) < 62
                and max(ImageStat.Stat(diff).mean) < 40
            ):
                return tuple(round(v * frame.width / 152) for v in box)
    return None


def anchor_info(reference, row):
    w, h = reference.size
    box = tuple(round(v * n) for v, n in zip(row["bounds"], (w, h, w, h)))
    crop = reference.crop(box).convert("L")
    edges = crop.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 42 else 0)
    if crop.width < 8 or crop.height < 5 or ImageStat.Stat(edges).mean[0] < 8:
        return None
    return box, crop, edges


def preview_model_visible(image):
    box = (0.31, 0.18, 0.69, 0.32)
    region = image.convert("RGB").crop(
        tuple(round(v * n) for v, n in zip(box, image.size * 2))
    )
    gold = sum(1 for r, g, b in region.getdata() if r - b > 60 and g - b > 35)
    return gold > region.width * region.height * 0.09


def score_anchor(frame, anchor):
    box, crop, edges = anchor
    candidate = frame.crop(box).convert("L")
    ca, cb = ImageStat.Stat(candidate).stddev[0], ImageStat.Stat(crop).stddev[0]
    if min(ca, cb) < 7:
        return 255.0
    delta = (
        2
        * ImageStat.Stat(
            ImageChops.subtract(candidate, crop, scale=2, offset=128)
        ).stddev[0]
    )
    corr = (ca * ca + cb * cb - delta * delta) / (2 * ca * cb)
    distance = ImageStat.Stat(ImageChops.difference(candidate, crop), edges).mean[0]
    return round(max(distance, (1 - min(1, corr)) * 150), 1)


def bounded(tap, previous, first):
    return [max(0, math.floor(previous - tap[1])), max(0, math.ceil(first - tap[0]))]


def animation_result(hits, gaps):
    if hits:
        return "seen"
    return "not_seen" if gaps and max(gaps) <= 75 else "unknown"


def analyse(page, folder, out, capture, tap, final_png, rows):
    pts = capture.pts
    if (
        any(b <= a for a, b in zip(pts, pts[1:]))
        or not pts
        or not pts[0] < tap[0] < pts[-1]
    ):
        raise Unmeasurable("触控时间与连续画面的时钟或覆盖范围不一致")
    frames = folder / "frames"
    frames.mkdir()
    run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(folder / "raw.h264"),
            "-vf",
            "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709",
            "-fps_mode",
            "passthrough",
            "-noautoscale",
            "-q:v",
            "2",
            str(frames / "%06d.jpg"),
        ],
        timeout=40,
    )
    files = sorted(frames.glob("*.jpg"))
    if len(files) != len(pts):
        raise Unmeasurable("解码帧数和设备 PTS 数不一致")
    with Image.open(files[-1]) as last:
        ref = last.convert("RGB")
    # Verify labels in the actual final encoded frame. Using its glyphs also
    # avoids coordinate and antialiasing drift between ADB and scrcpy.
    encoded = io.BytesIO()
    ref.resize((ref.width * 2, ref.height * 2), Image.Resampling.LANCZOS).save(
        encoded, format="PNG"
    )
    terminal_rows = read_ocr(encoded.getvalue())
    labels = []
    for label in CONTENT[page]:
        row = find(terminal_rows, label, 0, 0.96)
        if row and find(rows, label, 0, 0.96):
            info = anchor_info(ref, row)
            if info:
                labels.append((label, info))
    if (
        page == "主题专区"
        and find(terminal_rows, "主题专区", 0, 0.12)
        and find(rows, "主题专区", 0, 0.12)
    ):
        # The first theme card on this build is a blue 3D printer illustration.
        box = (0.06, 0.113, 0.285, 0.25)
        region = ref.crop(
            tuple(round(a * b) for a, b in zip(box, (ref.width, ref.height) * 2))
        )
        mask_count = sum(1 for r, g, b in region.getdata() if b - r > 65 and b - g > 16)
        if mask_count > region.width * region.height * 0.15:
            labels.append(("主题卡片打印机插图", anchor_info(ref, {"bounds": box})))
    if (
        page == "印章生成3D预览图"
        and find(rows, "你的印章已生成")
        and find(terminal_rows, "制作完成")
    ):
        # The preview for the selected pattern and handle renders above the
        # completion caption. Require the model itself to time this route.
        labels = []
        box = (0.31, 0.18, 0.69, 0.32)
        if preview_model_visible(ref):
            labels.append(("印章3D预览模型", anchor_info(ref, {"bounds": box})))
    labels = [(name, anchor) for name, anchor in labels if anchor]
    with Image.open(files[0]) as before, Image.open(files[-1]) as last:
        labels = [
            (name, a)
            for name, a in labels
            if score_anchor(before, a) > 50 and score_anchor(last, a) < 48
        ]
    heading_row = (
        find(terminal_rows, "作品预览", 0, 0.12) if page == "印章生成3D预览图" else None
    )
    heading = anchor_info(ref, heading_row) if heading_row else None
    heading_index = None
    refs = flask_references()
    trace = []
    hits = []
    for i, f in enumerate(files):
        with Image.open(f) as frame:
            region = flask_position(frame, refs) if pts[i] >= tap[0] else None
            scores = [score_anchor(frame, a) for _, a in labels]
            trace.append(
                {
                    "pts_ms": round(pts[i], 3),
                    "anchor_errors": scores,
                    "flask": bool(region),
                }
            )
            if heading:
                error = score_anchor(frame, heading)
                trace[-1]["preview_heading_error"] = error
                if heading_index is None and error < 48 and pts[i] >= tap[0]:
                    heading_index = i
            if region:
                if not hits:
                    frame.crop(region).save(out / "loading.png")
                hits.append(i)
    index = next(
        (
            i
            for i, t in enumerate(trace)
            if t["pts_ms"] >= tap[0]
            and any(v < 48 for v in t["anchor_errors"])
            and not t["flask"]
        ),
        None,
    )
    result = {
        "page": page,
        "status": "inconclusive",
        "animation": "seen" if hits else "unknown",
        "detail": "已点击来源入口，未取得能与来源页区分的目标业务内容。",
        "evidence": ["frames.json"],
    }
    if hits:
        result["evidence"].append("loading.png")
        h = hits[0]
        result["animation_first_range_ms"] = bounded(tap, pts[max(h - 1, 0)], pts[h])
    if index is not None and index > 0:
        first = trace[index]
        k = min(range(len(labels)), key=lambda k: first["anchor_errors"][k])
        name, (box, _, _) = labels[k]
        with Image.open(files[index]) as frame:
            frame.crop(box).save(out / "content.png")
        result.update(
            status="observed",
            duration_range_ms=bounded(tap, pts[index - 1], pts[index]),
            content_anchor=name,
            detail="真实触控至目标业务控件首次可辨认的区间。",
        )
        result["evidence"].append("content.png")
        until = index
        # Include the entire visible loading episode through the first content;
        # a captured flask after content appeared is still reported in the trace.
        gaps = [
            pts[i + 1] - max(pts[i], tap[0])
            for i in range(until)
            if pts[i + 1] >= tap[0]
        ]
        result["max_frame_gap_ms"] = round(max(gaps), 1) if gaps else None
        result["animation"] = animation_result(hits, gaps)
        stable = None
        for i in range(index, len(pts)):
            if trace[i]["anchor_errors"][k] >= 48 or trace[i]["flask"]:
                stable = None
            else:
                if stable is None:
                    stable = i
                if pts[i] - pts[stable] >= 150:
                    result["content_stable_range_ms"] = bounded(
                        tap, pts[stable - 1], pts[stable]
                    )
                    result["content_stable_confirmed_ms"] = math.ceil(pts[i] - tap[0])
                    break
    if page == "印章生成3D预览图":
        result["timing_scope"] = "generation_and_navigation"
        result["detail"] = (
            "从「下一步：完成」到3D模型可辨认的区间包含印章生成和页面跳转。"
        )
        if heading_index and index and heading_index <= index:
            heading_bracket = (pts[heading_index - 1], pts[heading_index])
            result["preview_content_range_ms"] = bounded(
                heading_bracket, pts[index - 1], pts[index]
            )
            result["preview_content_origin"] = "作品预览标题首次可辨认"
        else:
            result["detail"] += "录屏未取得可与模型帧配对的作品预览标题时刻。"
    if page == "Steam课程":
        result["detail"] += "成长页科创乐园进入科创课，以可辨认的课程入口计时。"
    (out / "frames.json").write_text(
        json.dumps(
            {
                "clock": "Android CLOCK_MONOTONIC milliseconds",
                "input_bracket_ms": list(tap),
                "target_anchors": [name for name, _ in labels],
                "frame_count": len(pts),
                "capture_error": capture.error,
                "frames": trace,
            },
            ensure_ascii=False,
        )
    )
    return result


def measure(device_id, page, output_dir, *, adb_bin=None):
    """Read one page, preserve only cropped, non-account evidence and monotonic frame data."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {"page": page, "status": "blocked", "animation": "unknown", "evidence": []}
    try:
        if page not in CONTENT:
            raise Unmeasurable("未知的加载页面")
        phone = Phone(device_id, adb_bin)
        point = phone.prepare(page)
        with tempfile.TemporaryDirectory(prefix="midscene-loading-") as tmp:
            with Capture(phone, Path(tmp)) as cap:
                time.sleep(0.20)
                tap = phone.timed_tap(point)
                result["status"] = "inconclusive"
                deadline = time.monotonic() + (30 if page == "印章生成3D预览图" else 11)
                wait_label = None
                while True:
                    time.sleep(0.35)
                    screenshot = phone.screen()
                    screenshot_upper = phone.clock_ms()
                    rows = read_ocr(screenshot)
                    if wait_label is None:
                        for name in ("印章生成中", "加载中"):
                            row = find(rows, name, 0.22, 0.82)
                            if row:
                                img = Image.open(io.BytesIO(screenshot))
                                box = tuple(
                                    round(v * n)
                                    for v, n in zip(row["bounds"], img.size * 2)
                                )
                                img.crop(box).save(out / "wait-label.png")
                                wait_label = name
                                break
                    failure = next(
                        (
                            find(rows, name)
                            for name in ("数据加载失败", "网络连接失败", "网络异常")
                            if find(rows, name)
                        ),
                        None,
                    )
                    ready = any(find(rows, a, 0, 0.96) for a in CONTENT[page])
                    if ready and page == "印章生成3D预览图":
                        ready = bool(
                            find(rows, "作品预览", 0, 0.12)
                        ) and preview_model_visible(Image.open(io.BytesIO(screenshot)))
                    if failure or ready or time.monotonic() >= deadline:
                        break
                time.sleep(0.45)
            result = analyse(page, Path(tmp), out, cap, tap, screenshot, rows)
            if ready and result["status"] != "observed":
                # The screenshot itself certifies a conservative upper bound if
                # the stream reconfigured during rotation or lost a content frame.
                ui = Image.open(io.BytesIO(screenshot))
                label = next((a for a in CONTENT[page] if find(rows, a, 0, 0.96)), None)
                if page == "印章生成3D预览图":
                    bounds = (0.31, 0.18, 0.69, 0.32)
                    label = "印章3D预览模型"
                else:
                    bounds = find(rows, label, 0, 0.96)["bounds"] if label else None
                if bounds and screenshot_upper >= tap[0]:
                    box = tuple(round(v * n) for v, n in zip(bounds, ui.size * 2))
                    ui.crop(box).save(out / "confirmed-content.png")
                    result.update(
                        content_anchor=label,
                        duration_range_ms=[0, screenshot_upper - tap[0]],
                        detail="已在后续截图确认目标内容，未定位首个可辨认视频帧，仅取得耗时上界。",
                    )
                    result["evidence"].append("confirmed-content.png")
            if failure and result["status"] != "observed":
                bounds = failure["bounds"]
                img = Image.open(io.BytesIO(screenshot))
                img.crop(
                    tuple(round(v * n) for v, n in zip(bounds, img.size * 2))
                ).save(out / "load-error.png")
                result["detail"] = (
                    "目标页显示数据或网络加载失败，未取得业务内容就绪时间。"
                )
                result["evidence"].append("load-error.png")
            if wait_label:
                result["observed_wait_label"] = wait_label
                result["evidence"].append("wait-label.png")
    except (Unmeasurable, OSError, subprocess.SubprocessError, ValueError) as exc:
        result["detail"] = (
            str(exc)
            if isinstance(exc, Unmeasurable)
            else "采集失败（" + type(exc).__name__ + "）"
        )
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result
