#!/usr/bin/env bash
# Local services and throwaway databases only. No workers are installed or enabled.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch="$(mktemp -d "${TMPDIR:-/tmp}/delivery-tests.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
export WEB_ACCEPTANCE_BROWSER_TEST=1 PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX="$scratch/cache" TASK_AUTH_DB="$scratch/auth.sqlite3"
export TASK_UI_EXECUTION_DB="$scratch/mobile.sqlite3"
unset MIDSCENE_WEB_ACCEPTANCE_CONFIG
for src in deploy/install-server.sh deploy/install-delivery-assets.sh; do bash -n "$src"; done
for src in js/{workbench-delivery,delivery-knowledge,visual-regression,web-acceptance,ui-simple-entry,ui-practice-knowledge,workbench-versions}.js deploy/web-acceptance/{run-case,ai-usage}.cjs; do
  node --check "$src"
done
python3 -m py_compile task_server/{access_control,response,requirement_design_http,delivery_knowledge_http,visual_regression_http,web_acceptance_http,practice_knowledge_http}.py \
  task_server/services/{agent_service,yaml_service,yaml_executable_scorer,delivery_knowledge,visual_regression*,web_acceptance*,pc_usage,requirement_design,requirement_design_model,requirement_command_jobs,requirement_defect_retest}.py
python3 -m pytest -q -p no:cacheprovider tests/test_{delivery_knowledge,visual_regression*,web_acceptance*,workbench_delivery*}.py
node --test tests/workbench_delivery.test.js
python3 tests/backend_static_checks.py
python3 tests/frontend_static_checks.py
python3 ai_skills/evals/run_skill_evals.py
git diff --check
