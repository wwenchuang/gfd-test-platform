"""Resolve a Feishu story URL to a read-only workbench entry without network access."""
import argparse
import re
import sys

ENTRY = 'https://qa-workbench.gongfudou.com/task-manager.html?workbench_view=home#qa-story='
STORY = re.compile(r'https://project\.feishu\.cn/([a-zA-Z0-9_-]{1,128})/story/detail/'
                   r'([1-9][0-9]{0,19})/?(?:[?#][^\s]*)?')


def workbench_link(source, version_id=None):
    match = STORY.fullmatch(source.strip())
    if not match:
        raise ValueError('请提供飞书项目中的完整需求链接。')
    if version_id is not None and not re.fullmatch(r'[1-9][0-9]{0,19}', version_id):
        raise ValueError('请使用飞书规划版本的数字编号，或留空。')
    return ENTRY + '/'.join(match.groups()) + ('/' + version_id if version_id else '')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url', nargs='?')
    parser.add_argument('--version-id')
    args = parser.parse_args()
    try:
        print(workbench_link(args.url if args.url is not None else sys.stdin.read(), args.version_id))
    except ValueError as error:
        parser.error(str(error))
