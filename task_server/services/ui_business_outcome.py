"""Distinguish a blocked preflight from the Runner's raw terminal state."""
import re


# Older Runner versions emitted this exact message without business_executed.
# Match the whole receipt. Assertion output may quote the same text.
_LEGACY_BLOCK = re.compile(r'(?:环境预检|覆盖安装|安装预检)阻塞：[^\r\n]+业务(?:冒烟|用例|测试)未执行。?')


def is_preflight_blocked(attempt):
    result = attempt.get('result')
    result = result if isinstance(result, dict) else {}
    if (attempt.get('status') == 'blocked' or attempt.get('block_code') == 'fixture_preflight'
            or result.get('business_executed') is False):
        return True
    return any(isinstance(text, str) and _LEGACY_BLOCK.fullmatch(text.strip())
               for text in (result.get('stderr'), attempt.get('block_message')))
