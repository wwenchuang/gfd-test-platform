#!/usr/bin/env bash
# Run isolated checks against an explicit checkout. Does not start platform services.
set -eu
src="$(cd "${1:?请传入待核对的测试平台仓库路径}" && pwd)"
here="$(cd "$(dirname "$0")" && pwd)"
py="${PYTHON:-python3}"
temp="$(mktemp -d "${TMPDIR:-/tmp}/qa-audit.XXXXXXXX")"
trap 'rm -rf -- "$temp"' EXIT
unset MIDSCENE_WEB_ACCEPTANCE_CONFIG
export TASK_AUTH_DB="$temp/auth.sqlite3" TASK_UI_EXECUTION_DB="$temp/mobile.sqlite3"
export PYTHONPATH="$src:$src/tests" PYTHONDONTWRITEBYTECODE=1
export REPORTS_VIEW="$src/api-testing-ui/src/views/ReportsView.vue"
cd "$here"
py_status=0
js_status=0
"$py" -B -m pytest -q --tb=short -p no:cacheprovider test_audit*.py || py_status=$?
node --test --test-reporter=tap test_audit_report_case.cjs || js_status=$?
printf 'pytest=%s node=%s\n' "$py_status" "$js_status"
test "$py_status" -eq 0 && test "$js_status" -eq 0
