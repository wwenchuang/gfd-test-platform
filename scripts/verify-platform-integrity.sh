#!/usr/bin/env bash
# Offline acceptance. Use installed project dependencies and local browser fixtures.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch="$(mktemp -d "${TMPDIR:-/tmp}/platform-integrity.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
export PYTHON="${PYTHON:-python3}" PYTHONPATH="$PWD:$PWD/tests${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONPYCACHEPREFIX="$scratch/bytecode" PYTHONDONTWRITEBYTECODE=1
export TASK_AUTH_DB="$scratch/auth.sqlite" TASK_UI_EXECUTION_DB="$scratch/mobile.sqlite"
export WEB_ACCEPTANCE_BROWSER_TEST=1
unset MIDSCENE_WEB_ACCEPTANCE_CONFIG
printf '%s\n' '1 / 4  Original audit'
bash tests/platform_integrity/run.sh "$PWD" | tee "$scratch/audit.log"
grep -Eq '^30 passed in ' "$scratch/audit.log"
grep -Fxq '# pass 2' "$scratch/audit.log"
printf '%s\n' '2 / 4  Services and browser journeys'
"$PYTHON" ai_skills/evals/run_skill_evals.py | tee "$scratch/contracts.json"
"$PYTHON" -c 'import json,sys; result=json.load(open(sys.argv[1])); sys.exit(0 if result.get("ok") and result.get("mode") == "contract" and result.get("fixture_count", 0) > 0 else 1)' "$scratch/contracts.json"
shopt -s nullglob
"$PYTHON" -B -m pytest -q -rs -p no:cacheprovider --tb=short \
  tests/test_{confirmed_design_rules,design_quantities,design_workbench_flow,source_recheck_resilience,dense_mobile_source,ui_path_exploration,failure_analysis*}.py \
  tests/test_{completed_design_*,design_local_source_isolation,design_batch_traceability,design_batch_id_whitespace,long_source_review_pages,design_retry_readback,design_only_resume,prd_review_view,prd_row_binding,prd_row_equivalent,prd_inventory_batches,prd_reconcile_chunks,prd_context_metadata,prd_duplicate_cells,embedded_prd_source_ids,pilot_skill_evidence,delivery_knowledge,optional_worker_monitor,visual_regression*,web_acceptance*,agent_requirement_boundaries,agiletc_requirement_sync,feishu*,my_test_versions,mobile_device_preflight,platform_mcp*,requirement*,server_log_monitor*,workbench*,review*,mobile_build_groups,mobile_defect_retest,mobile_release*,mobile_smoke_node,mobile_notice_acceptance,mobile_qa*,ui_schedule*,practice_knowledge*,practice_performance_http,ui_execution_*,ui_batch_report_*,ui_yaml_candidate,ui_batch_notification,ui_release_report_request,ui_report_presentation,report_integrity,design_frame_integrity,ui_business_outcome,daily_ui_schedule_workers}.py \
  | tee "$scratch/services.log"
grep -Eq '^[1-9][0-9]* passed in ' "$scratch/services.log"
printf '%s\n' '3 / 4  Workbench'
node --test --test-concurrency=2 --test-reporter=tap \
  tests/{ui_simple_entry_check,workbench_companion_check,ui_batch_report_check,ui_batch_attempt_outcome_check,ui_report_attempt_browser_check,optional_worker_monitor_check,design_material_picker_check,ui_schedules_browser_check,mobile_qa_check}.js \
  tests/{mobile_release_status_browser,workflow_trace_browser,requirement_design_error_reason,requirement_design_retry,requirement_workbench_layout_browser,workbench_delivery,workbench_project_home,workbench_failure_report_browser}.test.js \
  | tee "$scratch/workbench.log"
grep -Fxq '# skipped 0' "$scratch/workbench.log"
printf '%s\n' '4 / 4  Static checks'
"$PYTHON" -m py_compile task_server/{router,access_control}.py \
  task_server/api_testing/{tasks,executor,services/execution_service}.py task_server/requirement_design_http.py \
  task_server/services/{completed_design_repair,completed_design_source,completed_design_delivery,requirement_report_correction,mobile_qa_reviewed,mobile_qa_special,requirement_version_case_design,feishu_build_plan,mobile_smoke_node,mobile_defect_retest,requirement_joint_guard,requirement_api_scenarios,requirement_api_design,requirement_api_defects,requirement_api_workbench,feishu_development_design,feishu_requirement_sync,feishu_prd_first,requirement_joint,requirement_api_joint,requirement_command_jobs,requirement_agent_command,requirement_coverage,requirement_design_model,requirement_progress,requirement_version_scope,requirement_version_report,requirement_version_execution,my_test_versions}.py \
  task_server/services/{agent_service,yaml_service,yaml_executable_scorer,ui_business_outcome,ui_schedule_results,ui_schedule_service,ui_report_presentation,ui_batch_report_service,requirement_api_command,delivery_knowledge}.py
for f in js/{workflow-navigation,mobile-qa,ui-schedules,ui-simple-entry,ui-batch-report,ui-test-home,workbench-project,workbench-companion,workbench-versions,delivery-knowledge,visual-regression,workflow-trace,ui-builds}.js; do
  node --check "$f"
done
"$PYTHON" tests/backend_static_checks.py
"$PYTHON" tests/frontend_static_checks.py
git diff --check
printf '%s\n' 'PLATFORM_INTEGRITY_OK'
