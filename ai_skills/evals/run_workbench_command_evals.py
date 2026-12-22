"""Run fixed workbench command examples against the live Qwen entry point."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from task_server.services.requirement_agent_command import parse_command

SCENARIOS = [
    ('design', '给多色线盒生成测试用例', ('design_cases', '多色线盒', None)),
    ('qa_finish', '多色线盒的可以出报告了，测试环境测试结束了',
     ('qa_report', '多色线盒', {'finish_qa': True})),
    ('qa_report_only', '给多色线盒出一份 QA 报告，别标记节点',
     ('qa_report', '多色线盒', {'finish_qa': False})),
    ('test', '帮我测一下多色线盒', ('run_tests', '多色线盒', None)),
    ('build', '用 Android Build 524 回归多色线盒',
     ('regress_build', '多色线盒', {'sequence': 524, 'platform': 'android'})),
    ('close', '用 iOS Build 235 回归多色线盒，通过后关闭缺陷 #123456',
     ('regress_build', '多色线盒', {'sequence': 235, 'platform': 'ios', 'issue': 123456})),
    ('retain', '用 Android Build 524 回归多色线盒，不要关闭缺陷 #123456',
     ('regress_build', '多色线盒', {'sequence': 524, 'platform': 'android'})),
    ('ambiguous_build', '用 Build 524 或 Build 525 回归多色线盒', None),
    ('read_only', '多色线盒现在做到哪一步了，只查进度', ('check_progress', '多色线盒', None)),
    ('next_step', '多色线盒测到哪了，下一步做什么', ('check_progress', '多色线盒', None)),
    ('report_status', '多色线盒已经出报告了吗', ('check_progress', '多色线盒', None)),
]


def main():
    errors = 0
    for name, command, expected in SCENARIOS:
        try:
            actual = parse_command(command)
        except ValueError:
            actual = None
        except (RuntimeError, OSError) as error:
            print(name, 'unavailable', type(error).__name__, flush=True)
            errors += 1
            continue
        passed = actual == expected
        print(name, 'pass' if passed else 'fail', flush=True)
        errors += not passed
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
