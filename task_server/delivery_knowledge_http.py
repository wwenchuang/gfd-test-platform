"""Manage a personal delivery-history index. There is no free-text ingestion endpoint."""
import sqlite3

from .services import business_line_service, delivery_knowledge as knowledge, requirement_design
from .services.ui_execution_contract import AccessDenied, require_ui_actor

BASE = "/api/platform/requirement-design/knowledge/deliveries"


def _scope(owner, app=None):
    profile = require_ui_actor(permission="ui.view", app_id=app)
    if not owner or profile["user_id"] != owner:
        raise AccessDenied("owner_mismatch")
    enabled = [{"id": row["package"], "name": row["name"]}
               for row in business_line_service.configured_test_applications()]
    allowed = (profile.get("scope") or {}).get("ui_apps")
    enabled = [row for row in enabled if allowed == "*" or row["id"] in (allowed or [])]
    apps = [row["id"] for row in enabled if app is None or row["id"] == app]
    if not apps:
        raise AccessDenied("app_forbidden")
    return enabled, apps


def related(app, question):
    from .services.operation_attribution import current_actor
    actor = current_actor()
    owner = actor.get("user_id")
    if not owner or not requirement_design.authorized(owner, actor.get("username")):
        return []
    _scope(owner, app)
    return knowledge.search(owner, app, question)


def _page(value, maximum):
    if not isinstance(value, str) or not value.isascii() or not value.isdigit() or len(value) > 6:
        raise ValueError("分页参数无效")
    if not 1 <= int(value) <= maximum:
        raise ValueError("分页参数超出范围")
    return int(value)


def register_routes(route_get, route_post):
    from .requirement_design_http import _params, _serve

    def serve(handler, operation):
        try:
            _serve(handler, operation)
        except (sqlite3.Error, OSError):
            handler._json({"ok": False, "error": "交付记录暂时无法读取，请稍后重试"}, 503)

    @route_get(BASE)
    def listing(handler, qs):
        def read(owner, _username):
            _params(qs, (), optional=("app_id", "q", "page", "page_size", "status"))
            enabled, apps = _scope(owner, qs.get("app_id"))
            status = qs.get("status", "active")
            query = qs.get("q", "")
            if (not isinstance(query, str) or len(query) > 200
                    or status not in ("active", "withdrawn", "expired", "all")):
                raise ValueError("查询条件无效")
            result = knowledge.list_items(owner, apps, q=query.strip(), status=status,
                                          page=_page(qs.get("page", "1"), 999999),
                                          page_size=_page(qs.get("page_size", "20"), 50))
            return dict(result, apps=enabled)
        serve(handler, read)

    @route_post(BASE + "/withdraw")
    def withdraw(handler, qs):
        def change(owner, _username):
            _params(qs, ())
            body = handler._body()
            _params(body, ("id",))
            if not isinstance(body["id"], str) or not knowledge.DIGEST.fullmatch(body["id"]):
                raise ValueError("记录编号无效")
            _, apps = _scope(owner)
            return knowledge.withdraw(owner, apps, body["id"])
        serve(handler, change)

    @route_post(BASE + "/retry")
    def retry(handler, qs):
        def collect(owner, _username):
            _params(qs, ())
            body = handler._body()
            _params(body, (), optional=("app_id",))
            if "app_id" in body and (not isinstance(body["app_id"], str) or not body["app_id"]):
                raise ValueError("应用编号无效")
            _, apps = _scope(owner, body.get("app_id"))
            return knowledge.retry(owner, apps)
        serve(handler, collect)
