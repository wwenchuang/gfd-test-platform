#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_DIR="${OUT_DIR:-${SRC_DIR}/dist}"
VERSION="${VERSION:-$(date +%Y%m%d-%H%M%S)}"
KEEP_PACKAGES="${KEEP_PACKAGES:-5}"
PACKAGE_NAME="midscene-task-platform-${VERSION}.tar.gz"

# Do not create or prune output packages if static sources cannot be checked.
static_sources=("${SRC_DIR}/task-manager.html" "${SRC_DIR}/trace-viewer.html")
for source in "${SRC_DIR}/assets" "${SRC_DIR}/css" "${SRC_DIR}/js" "${SRC_DIR}/api-test"; do
  if [ -e "${source}" ] || [ -L "${source}" ]; then static_sources+=("${source}"); fi
done
# stdout is reserved for the package path (release-server captures it).
python3 "${SCRIPT_DIR}/static_evidence_guard.py" "${static_sources[@]}" >&2

mkdir -p "${OUT_DIR}"
find "${OUT_DIR}" -name "._*" -delete 2>/dev/null || true
find "${OUT_DIR}" -name ".DS_Store" -delete 2>/dev/null || true
tmp_dir="$(mktemp -d)"
trap 'rm -rf "${tmp_dir}"' EXIT

pkg_dir="${tmp_dir}/midscene-task-platform"
mkdir -p "${pkg_dir}"

cp "${SRC_DIR}/midscene-upload.py" "${pkg_dir}/"
cp "${SRC_DIR}/midscene_upload_compat.py" "${pkg_dir}/"
cp "${SRC_DIR}/requirements-api-testing.txt" "${pkg_dir}/"
cp "${SRC_DIR}/requirements-api-testing-dev.txt" "${pkg_dir}/"
cp "${SRC_DIR}/task-manager.html" "${pkg_dir}/"
cp "${SRC_DIR}/trace-viewer.html" "${pkg_dir}/"
cp "${SRC_DIR}/sonic-midscene-task-runner.groovy" "${pkg_dir}/"
for runner_file in "windows-midscene-runner.py" "mac-midscene-runner.py" "mobile_monkey_runner.py" "runner_monkey_job.py" "mobile_tracking_runner.py" "mobile_tracking_ios.py" "mobile_tracking_ios_probe.py" "mobile_tracking_observer.py" "mobile_tracking_label.swift" "run-mac-midscene-runner.sh"; do
  if [ -f "${SRC_DIR}/${runner_file}" ]; then
    cp "${SRC_DIR}/${runner_file}" "${pkg_dir}/"
  fi
done
# Keep Runner imports and their relative resources in the same layout on a clean install.
while IFS= read -r path; do
  mkdir -p "$(dirname "${pkg_dir}/${path}")"
  install -m 0644 "${SRC_DIR}/${path}" "${pkg_dir}/${path}"
done < "${SCRIPT_DIR}/requirement-intake/runtime-files.txt"
if [ -d "${SRC_DIR}/assets" ]; then
  cp -R "${SRC_DIR}/assets" "${pkg_dir}/"
fi
if [ -d "${SRC_DIR}/api-test" ]; then
  cp -R "${SRC_DIR}/api-test" "${pkg_dir}/"
fi
if [ -d "${SRC_DIR}/ai-gateway" ]; then
  mkdir -p "${pkg_dir}/ai-gateway"
  cp -R "${SRC_DIR}/ai-gateway/config" "${pkg_dir}/ai-gateway/"
  cp -R "${SRC_DIR}/ai-gateway/prompts" "${pkg_dir}/ai-gateway/"
  cp -R "${SRC_DIR}/ai-gateway/validators" "${pkg_dir}/ai-gateway/"
  cp -R "${SRC_DIR}/ai-gateway/agent" "${pkg_dir}/ai-gateway/"
  cp "${SRC_DIR}/ai-gateway/package.json" "${pkg_dir}/ai-gateway/"
  cp "${SRC_DIR}/ai-gateway/package-lock.json" "${pkg_dir}/ai-gateway/" 2>/dev/null || true
  cp "${SRC_DIR}/ai-gateway/.env.example" "${pkg_dir}/ai-gateway/"
  cp "${SRC_DIR}/ai-gateway/server.js" "${pkg_dir}/ai-gateway/"
  cp "${SRC_DIR}/ai-gateway/gateway-auth.js" "${pkg_dir}/ai-gateway/"
  cp "${SRC_DIR}/ai-gateway/native-video-upload.js" "${pkg_dir}/ai-gateway/"
  cp "${SRC_DIR}/ai-gateway/README.md" "${pkg_dir}/ai-gateway/"
  mkdir -p "${pkg_dir}/ai-gateway/agent-assets"
  touch "${pkg_dir}/ai-gateway/agent-assets/.gitkeep"
fi
if [ -d "${SRC_DIR}/css" ]; then
  cp -R "${SRC_DIR}/css" "${pkg_dir}/"
fi
if [ -d "${SRC_DIR}/js" ]; then
  cp -R "${SRC_DIR}/js" "${pkg_dir}/"
fi
cp -R "${SRC_DIR}/ai_skills" "${pkg_dir}/"
if [ -d "${SRC_DIR}/task_server" ]; then
  cp -R "${SRC_DIR}/task_server" "${pkg_dir}/"
fi
install -d -m 0755 "${pkg_dir}/tools"
install -m 0644 "${SRC_DIR}/tools/failure_agent_acceptance.py" "${pkg_dir}/tools/failure_agent_acceptance.py"
if [ -f "${SRC_DIR}/scripts/week12_triage/review.py" ]; then
  install -d -m 0755 "${pkg_dir}/scripts/week12_triage"
  for item in review.py fixtures.py; do
    install -m 0644 "${SRC_DIR}/scripts/week12_triage/${item}" "${pkg_dir}/scripts/week12_triage/${item}"
  done
fi
if [ -f "${SRC_DIR}/scripts/week11_runner/recovery_drill.py" ]; then
  install -d -m 0755 "${pkg_dir}/scripts/week11_runner"
  install -m 0644 "${SRC_DIR}/scripts/week11_runner/recovery_drill.py" "${pkg_dir}/scripts/week11_runner/recovery_drill.py"
fi
if [ -f "${SRC_DIR}/schemas/run-result.json" ]; then
  install -d -m 0755 "${pkg_dir}/schemas"
  install -m 0644 "${SRC_DIR}/schemas/run-result.json" "${pkg_dir}/schemas/run-result.json"
fi
if [ -d "${SRC_DIR}/scripts/week10_mcp" ]; then
  mcp_src="${SRC_DIR}/scripts/week10_mcp"
  mcp_dest="${pkg_dir}/scripts/week10_mcp"
  mkdir -p "${mcp_dest}"
  for item in server.mjs host.mjs qwen.mjs acceptance.mjs contract.test.mjs test-peer.mjs package.json package-lock.json README.md; do
    cp "${mcp_src}/${item}" "${mcp_dest}/"
  done
fi
if [ -d "${SRC_DIR}/load_agent" ]; then
  cp -R "${SRC_DIR}/load_agent" "${pkg_dir}/"
fi
if [ -d "${SRC_DIR}/legacy" ]; then
  mkdir -p "${pkg_dir}/legacy"
  if [ -f "${SRC_DIR}/legacy/midscene-upload.legacy.py" ]; then
    cp "${SRC_DIR}/legacy/midscene-upload.legacy.py" "${pkg_dir}/legacy/"
  fi
fi
cp -R "${SRC_DIR}/deploy" "${pkg_dir}/"
if [ -f "${SRC_DIR}/README.md" ]; then
  cp "${SRC_DIR}/README.md" "${pkg_dir}/"
fi
if [ -f "${SRC_DIR}/package.json" ]; then
  cp "${SRC_DIR}/package.json" "${pkg_dir}/"
fi
if [ -f "${SRC_DIR}/package-lock.json" ]; then
  cp "${SRC_DIR}/package-lock.json" "${pkg_dir}/"
fi
if [ -d "${SRC_DIR}/docs" ]; then
  cp -R "${SRC_DIR}/docs" "${pkg_dir}/"
fi
for dir in "server-tasks" "server-tasks-all"; do
  if [ -d "${SRC_DIR}/${dir}" ]; then
    cp -R "${SRC_DIR}/${dir}" "${pkg_dir}/"
  fi
done
if [ -d "${SRC_DIR}/tests" ]; then
  cp -R "${SRC_DIR}/tests" "${pkg_dir}/"
  rm -rf "${pkg_dir}/tests/artifacts"
fi

find "${pkg_dir}" -name ".DS_Store" -delete
find "${pkg_dir}" -name "._*" -delete
find "${pkg_dir}" -name "__MACOSX" -type d -prune -exec rm -rf {} +
find "${pkg_dir}" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "${pkg_dir}" -name ".pytest_cache" -type d -prune -exec rm -rf {} +
find "${pkg_dir}" -name "node_modules" -type d -prune -exec rm -rf {} +
find "${pkg_dir}" -name "dist" -type d -prune -exec rm -rf {} +
find "${pkg_dir}" -name "logs" -type d -prune -exec rm -rf {} +
find "${pkg_dir}" -name "*.tar.gz" -delete
find "${pkg_dir}" -name "*.zip" -delete
find "${pkg_dir}" -name "*.log" -delete
find "${pkg_dir}" -type f \( -name ".env" -o -name "credential.json" -o -name "identity.sqlite3" \) -delete
find "${pkg_dir}" -type d \( -name "load-agent-data" -o -name "datasets" \) -prune -exec rm -rf {} +
tar -C "${tmp_dir}" -czf "${OUT_DIR}/${PACKAGE_NAME}" "midscene-task-platform"

if [ "${KEEP_PACKAGES}" -gt 0 ] 2>/dev/null; then
  index=0
  while IFS= read -r pkg; do
    [ -n "${pkg}" ] || continue
    index=$((index + 1))
    if [ "${index}" -gt "${KEEP_PACKAGES}" ]; then
      rm -f "${pkg}"
    fi
  done < <(ls -1t "${OUT_DIR}"/midscene-task-platform-*.tar.gz 2>/dev/null || true)
fi

echo "${OUT_DIR}/${PACKAGE_NAME}"
