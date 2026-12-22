"""Private visual evidence routes. No URL, upload, inline HTML, path, or executable input."""
import sqlite3
import threading

from .services import visual_regression as service
from .services.visual_regression_evidence import BASE

_SLOTS = threading.BoundedSemaphore(2)


def _serve(handler, operation, binary=False):
    if service.evidence.Image is None:
        return handler._json(dict(ok=False, error='视觉比对尚未安装图像处理组件 Pillow'), 503)
    if not _SLOTS.acquire(timeout=2):
        return handler._json(dict(ok=False, error='正在核对其他截图，请稍后再试'), 429)
    try:
        try:
            result = operation()
        except service.Conflict as exc:
            error, status = str(exc), 409
        except PermissionError:
            error, status = '当前账号没有这个应用的视觉复核权限', 403
        except FileNotFoundError:
            error, status = '未找到当前账号的截图或基线，请刷新列表', 404
        except (ValueError, TypeError) as exc:
            error, status = (str(exc) if isinstance(exc, ValueError) and any('\u4e00' <= c <= '\u9fff' for c in str(exc))
                             else '请检查筛选条件或截图格式'), 400
        except (OSError, sqlite3.Error, RuntimeError):
            error, status = '证据暂时无法读取或保存，请稍后重试并检查存储空间', 503
        else:
            if not binary:
                return handler._json(dict(ok=True, **result), 200)
            handler.send_response(200)
            for key, value in {'Content-Type': 'image/png', 'Content-Length': str(len(result)),
                               'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
                               'Content-Security-Policy': "sandbox; default-src 'none'",
                               'Referrer-Policy': 'no-referrer'}.items():
                handler.send_header(key, value)
            handler.end_headers()
            if getattr(handler, 'command', '') != 'HEAD':
                handler.wfile.write(result)
            return
        handler._json(dict(ok=False, error=error), status)
    finally:
        _SLOTS.release()


def register_routes(route_get, route_post):
    @route_get(BASE)
    def list_visual(handler, qs):
        _serve(handler, lambda: service.dashboard(qs))

    @route_get(BASE + '/image')
    def read_image(handler, qs):
        def read():
            if set(qs) != {'kind', 'id'}:
                raise ValueError('请指定截图类型和编号')
            return service.image(qs['kind'], qs['id'])
        _serve(handler, read, binary=True)

    def post(action, fn, name):
        @route_post(BASE + '/' + action)
        def update(handler, qs):
            def perform():
                body = handler._body()
                if qs or not isinstance(body, dict):
                    raise ValueError('请检查提交内容')
                return {name: fn(body)}
            _serve(handler, perform)
    post('approve', service.approve, 'baseline')
    post('revoke', service.revoke, 'baseline')
    post('check', service.check, 'result')
