"""Positive QA identification for requirement-only API executions."""
import json
import re
from urllib.parse import urlsplit

from .requirement_environment import is_qa_host, qa_blocker


class EnvironmentMismatch(ValueError):
    def __init__(self):
        super().__init__("test_environment_mismatch")


def require_qa_selection(row):
    # Older commands have no test_environment and must also default to QA.
    try:
        stored = json.loads(row["result"]) if "result" in row.keys() else {}
        blocked = not isinstance(stored, dict) or qa_blocker(stored)
    except (AttributeError, TypeError, ValueError) as error:
        raise EnvironmentMismatch() from error
    if blocked:
        raise EnvironmentMismatch()


def verify_revision(session, repo, revision_id, project_id):
    from task_server.api_testing import access

    revision = repo.get_environment_revision(revision_id)
    server = repo.get_environment(revision.environment_id) if revision else None
    if (not server or server.project_id != project_id or server.status != "active"
            or server.active_revision_id != revision_id
            or access.environment_is_production(session, server.id)):
        raise EnvironmentMismatch()
    for name in (getattr(server, "name", None), getattr(revision, "name", None)):
        if (not isinstance(name, str) or re.search(r"正式|生产|线上|预发|非测试|prod|staging", name, re.I)
                or not re.search(r"测试环境|^测试$|(?<![a-z])(qa|test)(?![a-z])", name, re.I)):
            raise EnvironmentMismatch()
    return server


def verify_base(actual, expected=None):
    """Accept the approved HTTPS endpoint only. A QA string in the path is not evidence."""
    try:
        base = urlsplit(actual)
        if (base.scheme == "https" and base.hostname and base.username is None
                and not base.query and not base.fragment and base.port != 0 and "\\" not in actual
                and is_qa_host(base.hostname)
                and (expected is None or actual.rstrip("/") == expected.rstrip("/"))):
            return
    except (AttributeError, TypeError, ValueError):
        pass
    raise EnvironmentMismatch()


def requires_qa(execution):
    snapshot = execution.request_snapshot or {}
    # Older stand-alone debug jobs predate the explicit flag.
    return ((snapshot.get("task") or {}).get("type") == "requirement_joint"
            or snapshot.get("requirement_qa") is True
            or (execution.execution_type == "debug"
                and str(getattr(execution, "idempotency_key", "")).startswith("requirement-api-")))
