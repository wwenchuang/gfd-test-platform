"""Authenticated PC website QA catalogue, submissions and read-only reports."""
from .services import web_acceptance as web
from .services.operation_attribution import current_actor

BASE = '/api/platform/web-acceptance'


def _serve(handler, fn, *, image=False, code=200):
    if current_actor().get('kind') != 'user':
        return handler._json({'ok':False, 'error':'请先登录测试平台。'}, 401)
    try:
        payload = fn()
    except PermissionError:
        message, status = '当前账号无权执行或查看该任务。', 403
    except LookupError:
        message, status = '未找到对应记录或没有查看权限。', 404
    except web.Conflict as exc:
        message, status = str(exc), 409
    except (ValueError, TypeError):
        message, status = '请核对选中的站点和运行编号。', 400
    except web.Offline:
        message, status = 'PC 浏览器执行服务离线，请联系管理员。', 503
    except web.ConfigurationError as exc:
        message, status = str(exc), 503
    except Exception:
        message, status = 'PC 网站测试暂不可用，请稍后重试。', 503
    else:
        if not image:
            return handler._json(dict(ok=True, **payload), code)
        handler.send_response(200)
        handler.send_header('Content-Type','image/png')
        handler.send_header('Content-Length',str(len(payload)))
        handler.send_header('Cache-Control','private, no-store')
        handler.send_header('X-Content-Type-Options','nosniff')
        handler.end_headers()
        return handler.wfile.write(payload)
    handler._json({'ok':False, 'error':message}, status)


def _fields(qs, *names):
    if set(qs) != set(names):
        raise ValueError()


def register_routes(route_get, route_post):
    @route_get(BASE)
    def catalog(handler, qs):
        def load():
            return web.catalog(qs)
        return _serve(handler, load)

    @route_get(BASE + '/runs')
    def read(handler, qs):
        def load():
            _fields(qs, 'id')
            return {'run': web.read(qs['id'])}
        return _serve(handler, load)

    @route_get(BASE + '/screenshot')
    def screenshot(handler, qs):
        def load():
            _fields(qs, 'id', 'case_id')
            return web.screenshot(qs['id'], qs['case_id'])
        return _serve(handler, load, image=True)

    @route_post(BASE + '/local-usage')
    def local_usage(handler, qs):
        def post():
            from .services import pc_usage
            _fields(qs)
            if not 0 < int(handler.headers.get('Content-Length', 0)) <= 16384:
                raise ValueError()
            return pc_usage.save(handler._body())
        return _serve(handler, post)

    @route_post(BASE + '/runs')
    def submit(handler, qs):
        def post():
            _fields(qs)
            if not 0 <= int(handler.headers.get('Content-Length', 0)) <= 2048:
                raise ValueError()
            return {'run': web.submit(handler._body())}
        return _serve(handler, post, code=202)
