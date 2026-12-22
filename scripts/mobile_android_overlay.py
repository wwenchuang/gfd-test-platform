"""Overlay the exact Android release selected by a workbench installation job."""
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlsplit

from . import android_install_verify


TOOLS = Path(__file__).resolve().parent
PACKAGE = 'com.kfb.model'
DEVICES = {'ecbfd645', 'UQG0220513008845'}
BUILD_522_PAGE = 'https://www.pgyer.com/app/build/564c8b3246b741d74cd28fb5518ee7e9'
BUILD_522_SHA256 = '024948c8fc7cd5c00a432f9598daa28d546f1ba2f8cdc061e1079914b19ee41e'


class DistributionBuildChanged(ValueError):
    """The official download page never reached the selected build."""


def download(notice, apk):
    url = notice['url']
    page = urlsplit(url)
    if (page.scheme != 'https' or page.netloc not in ('www.pgyer.com', 'pgyer.com')
            or page.query or page.fragment
            or not re.fullmatch(r'/(?:app/build/)?[A-Za-z0-9_-]+/?', page.path)):
        raise ValueError('通知缺少有效的蒲公英发布页')
    pinned = (notice['version'], notice['code'], notice['build']) == ('2.0.5', '59', '522')
    if pinned and page.path.rstrip('/') == '/oY0S7Zg4':
        # This historical notice used a rolling link. Its original official build page is immutable.
        url = BUILD_522_PAGE
    raw = android_install_verify.checked([
        os.getenv('NODE_BIN', 'node'), str(TOOLS / 'pgy_web_download.cjs'), '--url', url,
        '--package', PACKAGE, '--version', notice['version'], '--build', notice['build'],
        '--output', str(apk)], timeout=300)
    receipt = json.loads(raw)
    if (not isinstance(receipt, dict) or receipt.get('file') != str(apk)
            or receipt.get('package') != PACKAGE or receipt.get('version') != notice['version']
            or receipt.get('build') != notice['build']
            or not re.fullmatch('[a-f0-9]{64}', str(receipt.get('sha256', '')))
            or pinned and receipt['sha256'] != BUILD_522_SHA256):
        raise ValueError('下载回执与选定构建不一致')
    aapt = os.getenv('AAPT_BIN') or (str(TOOLS / 'aapt2') if (TOOLS / 'aapt2').is_file() else 'aapt')
    metadata = android_install_verify.checked([aapt, 'dump', 'badging', str(apk)])
    package_line = next((line for line in metadata.splitlines() if line.startswith('package: ')), '')
    attrs = dict(re.findall(r"(\w+)='([^']*)'", package_line))
    if (attrs.get('name'), attrs.get('versionName'), attrs.get('versionCode')) != (
            PACKAGE, notice['version'], notice['code']):
        raise ValueError('实际 APK 清单与通知的应用、版本或版本号不一致')
    return url, receipt['sha256']


def last_update_time(adb, device):
    dump = android_install_verify.checked([adb, '-s', device, 'shell', 'dumpsys', 'package', PACKAGE])
    times = set(re.findall(r'^\s*lastUpdateTime=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$', dump, re.M))
    if len(times) != 1:
        raise ValueError('无法读取唯一的设备安装更新时间')
    return times.pop()


def install(job, runner):
    notice = job.get('release_install')
    device = job.get('device_id')
    if (device not in DEVICES or job.get('target_package') != PACKAGE
            or not isinstance(notice, dict)
            or not all(isinstance(notice.get(k), str) for k in ('url', 'version', 'code', 'build', 'message_id'))
            or not re.fullmatch(r'\d+(?:\.\d+)+', notice['version'])
            or not re.fullmatch(r'\d+', notice['code']) or not re.fullmatch(r'\d+', notice['build'])
            or not re.fullmatch(r'om_[a-zA-Z0-9]+', notice['message_id'])):
        raise ValueError('安装任务缺少手机版通知或目标设备、包名不匹配')
    adb, devices = runner.resolve_adb_with_devices(require_devices=True)
    if device not in devices:
        raise ValueError('指定 Android 设备未连接')
    with TemporaryDirectory(prefix='midscene-overlay-') as staging:
        apk = Path(staging) / 'build.apk'
        try:
            url, digest = download(notice, apk)
        except ValueError as error:
            if str(error) == '分发页的 Build 与所选构建不一致':
                raise DistributionBuildChanged(str(error)) from error
            raise
        before = last_update_time(adb, device)
        receipt = android_install_verify.install(SimpleNamespace(
            device=device, package=PACKAGE, version=notice['version'], code=notice['code'],
            apk=apk, adb=adb, mode='upgrade', sha256=digest))
        after = last_update_time(adb, device)
        if after <= before:
            raise ValueError('设备安装更新时间未前进，无法确认本次覆盖安装')
    return dict(receipt, code=notice['code'], build=notice['build'], message_id=notice['message_id'],
                download_page=url, before_last_update_time=before, after_last_update_time=after)
