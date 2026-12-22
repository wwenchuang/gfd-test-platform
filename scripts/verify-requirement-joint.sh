#!/usr/bin/env bash
# Recheck Skill, worker, API and UI contracts without a connected device, live model or QA credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch="$(mktemp -d "${TMPDIR:-/tmp}/requirement-joint.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
export PYTHON="${PYTHON:-python3}" PYTHONPATH="$PWD:$PWD/tests${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
unset MIDSCENE_FEISHU_REQUIREMENT_CONFIG MIDSCENE_REQUIREMENT_COMMAND_POLICY MIDSCENE_WEB_ACCEPTANCE_CONFIG
cases=(tests/test_embedded_prd_source_ids.py tests/test_pilot_skill_evidence.py tests/test_requirement_{skill*,joint*,api_joint,api_scope_check,api_defects,api_defect_origin,api_scenarios,agent_command,legacy_plan,progress_latest,version_scope*}.py)
for seed in 11 52 206; do
  export TASK_AUTH_DB="$scratch/auth-$seed.sqlite" TASK_UI_EXECUTION_DB="$scratch/ui-$seed.sqlite"
  printf 'PYTHONHASHSEED=%s\n' "$seed"
  PYTHONHASHSEED="$seed" "$PYTHON" -B -m pytest -q -rs --tb=short -p no:cacheprovider "${cases[@]}" | tee "$scratch/$seed.log"
  grep -Eq '^[1-9][0-9]* passed in ' "$scratch/$seed.log"
done
node --test --test-reporter=tap --test-name-pattern='joint |companion requires one assigned|签收必须|手机端从版本卡|只读试点的场景|原任务分开|个人节点进度|每日回归空状态|材料重读|只读核对' \
  tests/requirement_workbench_layout_browser.test.js tests/workbench_companion_check.js tests/workflow_api_gap_check.js | tee "$scratch/ui.log"
grep -Eq '^# pass [1-9][0-9]*$' "$scratch/ui.log"
grep -Fxq '# skipped 0' "$scratch/ui.log"
printf '%s\n' 'REQUIREMENT_JOINT_OK'
