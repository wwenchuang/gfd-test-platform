#!/usr/bin/env python3
"""Count declarations in one local policy without opening any service or printing input."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys


_CATEGORIES = ("未绑定", "仅调试", "异常", "已声明不适用", "范围已声明待实测")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unknown options and their values.
        raise ValueError()


def _one(values, default=None):
    if not values:
        return default
    if len(values) != 1:
        raise ValueError()
    return values[0]


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError()


def _number(value):
    return isinstance(value, str) and value.isascii() and value.isdigit()


def _category(policy, applicability):
    if not isinstance(policy, dict):
        return "异常"
    pinned = policy.get("planning_version_id")
    if pinned is not None and not _number(pinned):
        return "异常"
    if "joint_api" not in policy:
        debug = policy.get("api_test")
        if debug is not None and not isinstance(debug, dict):
            return "异常"
        return "仅调试" if debug else "未绑定"
    rule = policy["joint_api"]
    if not isinstance(rule, dict):
        return "异常"
    version = rule.get("planning_version_id")
    if not _number(version) or pinned not in (None, version):
        return "异常"
    state = applicability(policy, version_id=version)
    if state == "required" and (not rule.get("scenarios") or not rule.get("material_source_id")):
        return "未绑定"
    return {"required": "范围已声明待实测", "not_applicable": "已声明不适用"}.get(state, "异常")


def _counts():
    parser = _Parser(allow_abbrev=False, description="只核对本地接口联测声明，不访问服务，不验证执行结果。")
    parser.add_argument("--policy", action="append",
                        help="本地策略文件，默认使用 MIDSCENE_REQUIREMENT_COMMAND_POLICY")
    parser.add_argument("--project", action="append", help="与 --story 一起使用，精确选择一个项目")
    parser.add_argument("--story", action="append", help="与 --project 一起使用，精确选择一个数字需求编号")
    args = parser.parse_args()
    args.policy = _one(args.policy, os.getenv("MIDSCENE_REQUIREMENT_COMMAND_POLICY"))
    args.project, args.story = _one(args.project), _one(args.story)
    if (args.project is None) != (args.story is None):
        raise ValueError()
    if args.project is not None and (not args.project.strip() or not _number(args.story)):
        raise ValueError()
    if not args.policy or not Path(args.policy).is_file():
        raise ValueError()
    with Path(args.policy).open(encoding="utf-8") as source:
        projects = json.load(source, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    if not isinstance(projects, dict):
        raise ValueError()

    # Platform imports normally load the service environment. This command reads only the policy.
    os.environ["MIDSCENE_ENV_FILE"] = ""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        from task_server.services.requirement_api_joint import joint_applicability

    counts = dict.fromkeys(_CATEGORIES, 0)
    for project, rows in projects.items():
        if args.project is not None and project != args.project:
            continue
        if not project.strip() or project.strip() != project or not isinstance(rows, dict):
            raise ValueError()
        for story, entry in rows.items():
            if story == "_version_case_sync" or (args.story is not None and story != args.story):
                continue
            if not _number(story):
                raise ValueError()
            counts[_category(entry, joint_applicability)] += 1
    return counts


def main():
    try:
        counts = _counts()
    except Exception:
        # Never include an input path, identifier, raw exception or policy value in output.
        counts = dict.fromkeys(_CATEGORIES, 0)
        counts["异常"] = 1
    print(json.dumps(counts, ensure_ascii=False))
    if counts["异常"] or not any(counts.values()):
        return 2
    return int(bool(counts["未绑定"] or counts["仅调试"]))


if __name__ == "__main__":
    raise SystemExit(main())
