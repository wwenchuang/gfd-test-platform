#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/midscene-task-platform}"
WEB_DIR="${WEB_DIR:-/www/html}"
ENV_FILE="${ENV_FILE:-/opt/midscene.env}"
SERVICE_FILE="${SERVICE_FILE:-/etc/systemd/system/midscene-task.service}"
WORKER_SERVICE_FILE="${WORKER_SERVICE_FILE:-/etc/systemd/system/midscene-api-worker.service}"
SCHEDULER_SERVICE_FILE="${SCHEDULER_SERVICE_FILE:-/etc/systemd/system/midscene-api-scheduler.service}"
SERVICE_OVERRIDE_DIR="${SERVICE_OVERRIDE_DIR:-/etc/systemd/system/midscene-task.service.d}"
WORKER_SERVICE_OVERRIDE_DIR="${WORKER_SERVICE_OVERRIDE_DIR:-/etc/systemd/system/midscene-api-worker.service.d}"
SCHEDULER_SERVICE_OVERRIDE_DIR="${SCHEDULER_SERVICE_OVERRIDE_DIR:-/etc/systemd/system/midscene-api-scheduler.service.d}"
USER_NAME="${USER_NAME:-midscene}"
GROUP_NAME="${GROUP_NAME:-midscene}"
PORT="${PORT:-8091}"
AI_GATEWAY_PORT="${AI_GATEWAY_PORT:-8090}"
AI_GATEWAY_AUTH_BASE_URL="${AI_GATEWAY_AUTH_BASE_URL:-http://127.0.0.1:${PORT}}"
VENV_DIR="${VENV_DIR:-${APP_DIR}/.venv}"
WEB_CONTAINER="${WEB_CONTAINER:-sonic-server-272-midscene-reports-1}"
NGINX_CLIENT_MAX_BODY_SIZE="${NGINX_CLIENT_MAX_BODY_SIZE:-300m}"
NGINX_UPLOAD_LIMIT_CONF="${NGINX_UPLOAD_LIMIT_CONF:-/etc/nginx/conf.d/midscene-upload-size.conf}"
NGINX_STATIC_CACHE_CONF="${NGINX_STATIC_CACHE_CONF:-/etc/nginx/conf.d/midscene-static-cache.conf}"
RELEASE_REVISION="${RELEASE_REVISION:-}"
TASK_SERVICE_MEMORY_HIGH="${TASK_SERVICE_MEMORY_HIGH:-2G}"
TASK_SERVICE_MEMORY_MAX="${TASK_SERVICE_MEMORY_MAX:-3G}"
TASK_SERVICE_TASKS_MAX="${TASK_SERVICE_TASKS_MAX:-256}"
API_WORKER_MEMORY_HIGH="${API_WORKER_MEMORY_HIGH:-1G}"
API_WORKER_MEMORY_MAX="${API_WORKER_MEMORY_MAX:-1536M}"
API_SCHEDULER_MEMORY_MAX="${API_SCHEDULER_MEMORY_MAX:-512M}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

render_api_worker_unit() {
  awk -v app_dir="${APP_DIR}" -v venv_dir="${VENV_DIR}" '
    /^WorkingDirectory=/ {
      print "WorkingDirectory=" app_dir
      next
    }
    /^ExecStart=/ {
      print "ExecStart=" venv_dir "/bin/celery \\"
      next
    }
    { print }
  ' "${SCRIPT_DIR}/midscene-api-worker.service"
}

render_api_scheduler_unit() {
  awk -v app_dir="${APP_DIR}" -v venv_dir="${VENV_DIR}" '
    /^WorkingDirectory=/ {
      print "WorkingDirectory=" app_dir
      next
    }
    /^ExecStart=/ {
      print "ExecStart=" venv_dir "/bin/python -m task_server.api_testing.scheduler"
      next
    }
    { print }
  ' "${SCRIPT_DIR}/midscene-api-scheduler.service"
}

if [ "${1:-}" = "--render-api-worker-unit" ]; then
  render_api_worker_unit
  exit 0
fi

if [ "${1:-}" = "--render-api-scheduler-unit" ]; then
  render_api_scheduler_unit
  exit 0
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "请使用 root 或 sudo 执行：sudo bash deploy/install-server.sh"
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "缺少 python3，请先安装 Python 3"
  exit 1
fi

# Scan before package installation, service changes, or copying public files.
static_sources=("${SRC_DIR}/task-manager.html" "${SRC_DIR}/trace-viewer.html")
for source in "${SRC_DIR}/assets" "${SRC_DIR}/css" "${SRC_DIR}/js" "${SRC_DIR}/api-test"; do
  if [ -e "${source}" ] || [ -L "${source}" ]; then static_sources+=("${source}"); fi
done
# Reserve 79 exclusively for rejection before any installer side effect.
python3 "${SCRIPT_DIR}/static_evidence_guard.py" "${static_sources[@]}" || exit 79
trap 'status=$?; if [ "${status}" -eq 79 ]; then exit 80; fi' EXIT

# Validate the candidate against the saved schedules before replacing platform files.
python3 -IB "${SCRIPT_DIR}/3d-daily/verify_pairs.py" \
  "${SRC_DIR}/task_server/services/ui_case_platforms.py" \
  "${APP_DIR}/deploy/3d-daily/ios-counterparts.json" /var/lib/midscene-ui-schedules

if ! python3 - <<'PY' >/dev/null 2>&1
import pypdf
PY
then
  echo "未检测到 pypdf，正在安装（用于 Agent 解析 PDF 需求文档）..."
  pypdf_installed=0
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update
    apt-get install -y python3-pypdf && pypdf_installed=1
  elif command -v yum >/dev/null 2>&1; then
    yum install -y python3-pypdf && pypdf_installed=1
  fi
  if [ "${pypdf_installed}" -eq 0 ] && python3 -m pip --version >/dev/null 2>&1; then
    python3 -m pip install pypdf && pypdf_installed=1
  fi
  if [ "${pypdf_installed}" -eq 0 ]; then
    echo "警告：无法自动安装 pypdf；Agent 仍可运行，但 PDF 需求文档只能使用文件名/备注。建议手动安装 pypdf。"
  fi
fi

if ! getent group "${GROUP_NAME}" >/dev/null 2>&1; then
  groupadd --system "${GROUP_NAME}"
fi

if ! id "${USER_NAME}" >/dev/null 2>&1; then
  useradd --system --home "${APP_DIR}" --shell /usr/sbin/nologin -g "${GROUP_NAME}" "${USER_NAME}"
fi

install -d -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${APP_DIR}"
install -d -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${APP_DIR}/deploy"
install -d -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${APP_DIR}/deploy/3d-daily"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/3d-daily/baselines.json" "${APP_DIR}/deploy/3d-daily/baselines.json"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/3d-daily/ios-counterparts.json" "${APP_DIR}/deploy/3d-daily/ios-counterparts.json"
if [ -d "${SCRIPT_DIR}/load-agent" ]; then
  load_agent_env_backup=""
  if [ -f "${APP_DIR}/deploy/load-agent/.env" ]; then
    load_agent_env_backup="$(mktemp)"
    cp "${APP_DIR}/deploy/load-agent/.env" "${load_agent_env_backup}"
    chmod 0600 "${load_agent_env_backup}"
  fi
  rm -rf "${APP_DIR}/deploy/load-agent"
  cp -R "${SCRIPT_DIR}/load-agent" "${APP_DIR}/deploy/load-agent"
  rm -f "${APP_DIR}/deploy/load-agent/.env"
  if [ -n "${load_agent_env_backup}" ]; then
    install -m 0600 "${load_agent_env_backup}" "${APP_DIR}/deploy/load-agent/.env"
    rm -f "${load_agent_env_backup}"
  fi
  find "${APP_DIR}/deploy/load-agent" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/deploy/load-agent" -type f -name "*.sh" -exec chmod 0755 {} \;
  find "${APP_DIR}/deploy/load-agent" -type f ! -name "*.sh" -exec chmod 0644 {} \;
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/deploy/load-agent"
fi
# Running timers reference these release files; selections live in /var/lib.
for script in 3d-daily/run.py 3d-ios-nightly/nightly.py ui-schedules/dispatch.py ui-schedules/seed.py ui-schedules/install.sh; do
  install -D -m 0755 "${SCRIPT_DIR}/${script}" "${APP_DIR}/deploy/${script}"
done
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/midscene-upload.py" "${APP_DIR}/midscene-upload.py"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/midscene_upload_compat.py" "${APP_DIR}/midscene_upload_compat.py"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/task-manager.html" "${APP_DIR}/task-manager.html"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/trace-viewer.html" "${APP_DIR}/trace-viewer.html"
if [ -d "${SRC_DIR}/api-test" ]; then
  rm -rf "${APP_DIR}/api-test"
  cp -R "${SRC_DIR}/api-test" "${APP_DIR}/api-test"
  find "${APP_DIR}/api-test" -name "._*" -delete
  find "${APP_DIR}/api-test" -name ".DS_Store" -delete
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/api-test"
  find "${APP_DIR}/api-test" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/api-test" -type f -exec chmod 0644 {} \;
fi
if [ -d "${SRC_DIR}/assets" ]; then
  rm -rf "${APP_DIR}/assets"
  cp -R "${SRC_DIR}/assets" "${APP_DIR}/assets"
  find "${APP_DIR}/assets" -name "._*" -delete
  find "${APP_DIR}/assets" -name ".DS_Store" -delete
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/assets"
  find "${APP_DIR}/assets" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/assets" -type f -exec chmod 0644 {} \;
fi
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/install-server.sh" "${APP_DIR}/deploy/install-server.sh"
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/package-server.sh" "${APP_DIR}/deploy/package-server.sh"
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/update-main-server.sh" "${APP_DIR}/deploy/update-main-server.sh"
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/configure-sonic-restart.sh" "${APP_DIR}/deploy/configure-sonic-restart.sh"
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/sync-docker-web.sh" "${APP_DIR}/deploy/sync-docker-web.sh"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/static_evidence_guard.py" "${APP_DIR}/deploy/static_evidence_guard.py"
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/cleanup-server-packages.sh" "${APP_DIR}/deploy/cleanup-server-packages.sh"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/README.md" "${APP_DIR}/deploy/README.md"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/midscene.env.example" "${APP_DIR}/deploy/midscene.env.example"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/midscene-task.service" "${APP_DIR}/deploy/midscene-task.service"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/midscene-api-worker.service" "${APP_DIR}/deploy/midscene-api-worker.service"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/midscene-api-scheduler.service" "${APP_DIR}/deploy/midscene-api-scheduler.service"
install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/api-testing-migrate.sh" "${APP_DIR}/deploy/api-testing-migrate.sh"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/api-testing-compose.yml" "${APP_DIR}/deploy/api-testing-compose.yml"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/nginx-midscene-task.conf" "${APP_DIR}/deploy/nginx-midscene-task.conf"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SCRIPT_DIR}/nginx-static-cache.conf" "${APP_DIR}/deploy/nginx-static-cache.conf"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/requirements-api-testing.txt" "${APP_DIR}/requirements-api-testing.txt"
install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/requirements-api-testing-dev.txt" "${APP_DIR}/requirements-api-testing-dev.txt"
if [ -f "${SRC_DIR}/sonic-midscene-task-runner.groovy" ]; then
  install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/sonic-midscene-task-runner.groovy" "${APP_DIR}/sonic-midscene-task-runner.groovy"
  install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/sonic-midscene-task-runner.groovy" "/opt/sonic-midscene-task-runner.groovy"
fi
for runner_file in "windows-midscene-runner.py" "mac-midscene-runner.py" "mobile_monkey_runner.py" "runner_monkey_job.py" "mobile_tracking_ios_probe.py" "run-mac-midscene-runner.sh"; do
  if [ -f "${SRC_DIR}/${runner_file}" ]; then
    install -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/${runner_file}" "${APP_DIR}/${runner_file}"
  fi
done
while IFS= read -r path; do
  install -d -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "$(dirname "${APP_DIR}/${path}")"
  install -m 0644 -o "${USER_NAME}" -g "${GROUP_NAME}" "${SRC_DIR}/${path}" "${APP_DIR}/${path}"
done < "${SCRIPT_DIR}/requirement-intake/runtime-files.txt"
if [ -d "${WEB_DIR}" ]; then
  install -m 0644 "${SRC_DIR}/task-manager.html" "${WEB_DIR}/task-manager.html"
  install -m 0644 "${SRC_DIR}/trace-viewer.html" "${WEB_DIR}/trace-viewer.html"
  if [ -d "${SRC_DIR}/api-test" ]; then
    rm -rf "${WEB_DIR}/api-test"
    cp -R "${SRC_DIR}/api-test" "${WEB_DIR}/api-test"
    find "${WEB_DIR}/api-test" -name "._*" -delete
    find "${WEB_DIR}/api-test" -name ".DS_Store" -delete
    find "${WEB_DIR}/api-test" -type d -exec chmod 0755 {} \;
    find "${WEB_DIR}/api-test" -type f -exec chmod 0644 {} \;
  fi
  if [ -d "${SRC_DIR}/assets" ]; then
    rm -rf "${WEB_DIR}/assets"
    cp -R "${SRC_DIR}/assets" "${WEB_DIR}/assets"
    find "${WEB_DIR}/assets" -name "._*" -delete
    find "${WEB_DIR}/assets" -name ".DS_Store" -delete
    find "${WEB_DIR}/assets" -type d -exec chmod 0755 {} \;
    find "${WEB_DIR}/assets" -type f -exec chmod 0644 {} \;
  fi
  if [ -d "${SRC_DIR}/css" ]; then
    rm -rf "${WEB_DIR}/css"
    cp -R "${SRC_DIR}/css" "${WEB_DIR}/css"
    find "${WEB_DIR}/css" -name "._*" -delete
    find "${WEB_DIR}/css" -type d -exec chmod 0755 {} \;
    find "${WEB_DIR}/css" -type f -exec chmod 0644 {} \;
  fi
  if [ -d "${SRC_DIR}/js" ]; then
    rm -rf "${WEB_DIR}/js"
    cp -R "${SRC_DIR}/js" "${WEB_DIR}/js"
    find "${WEB_DIR}/js" -name "._*" -delete
    find "${WEB_DIR}/js" -type d -exec chmod 0755 {} \;
    find "${WEB_DIR}/js" -type f -exec chmod 0644 {} \;
  fi
fi

if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' | grep -qx "${WEB_CONTAINER}"; then
  mapfile -t existing_container_pages < <(docker exec "${WEB_CONTAINER}" sh -lc "find / -name task-manager.html 2>/dev/null" | tr -d '\r')
  container_pages=(
    "/usr/share/nginx/html/task-manager.html"
    "/usr/share/nginx/html/reports/task-manager.html"
    "/var/www/html/task-manager.html"
    "/www/html/task-manager.html"
    "${existing_container_pages[@]}"
  )
  deduped_container_pages=()
  seen_container_pages="|"
  for target_html in "${container_pages[@]}"; do
    target_html="$(printf '%s' "${target_html}" | tr -d '\r')"
    [ -n "${target_html}" ] || continue
    case "${seen_container_pages}" in
      *"|${target_html}|"*) continue ;;
    esac
    seen_container_pages="${seen_container_pages}${target_html}|"
    deduped_container_pages+=("${target_html}")
  done
  container_pages=("${deduped_container_pages[@]}")
  for target_html in "${container_pages[@]}"; do
    if [ -n "${target_html}" ]; then
      target_dir="$(dirname "${target_html}")"
      docker exec "${WEB_CONTAINER}" sh -lc "mkdir -p '${target_dir}'"
      docker exec "${WEB_CONTAINER}" sh -lc "if [ -f '${target_html}' ]; then cp '${target_html}' '${target_html}.bak.$(date +%Y%m%d-%H%M%S)'; fi"
      docker cp "${SRC_DIR}/task-manager.html" "${WEB_CONTAINER}:${target_html}"
      docker exec "${WEB_CONTAINER}" sh -lc "chmod 644 '${target_html}'"
      docker cp "${SRC_DIR}/trace-viewer.html" "${WEB_CONTAINER}:${target_dir}/trace-viewer.html"
      docker exec "${WEB_CONTAINER}" sh -lc "chmod 644 '${target_dir}/trace-viewer.html'"
      if [ -d "${SRC_DIR}/api-test" ]; then
        docker exec "${WEB_CONTAINER}" sh -lc "rm -rf '${target_dir}/api-test' && mkdir -p '${target_dir}'"
        docker cp "${SRC_DIR}/api-test" "${WEB_CONTAINER}:${target_dir}/api-test"
        docker exec "${WEB_CONTAINER}" sh -lc "find '${target_dir}/api-test' -type d -exec chmod 755 {} \\; && find '${target_dir}/api-test' -type f -exec chmod 644 {} \\;"
      fi
      if [ -d "${SRC_DIR}/assets" ]; then
        docker exec "${WEB_CONTAINER}" sh -lc "rm -rf '${target_dir}/assets' && mkdir -p '${target_dir}'"
        docker cp "${SRC_DIR}/assets" "${WEB_CONTAINER}:${target_dir}/assets"
        docker exec "${WEB_CONTAINER}" sh -lc "find '${target_dir}/assets' -type d -exec chmod 755 {} \\; && find '${target_dir}/assets' -type f -exec chmod 644 {} \\;"
      fi
      if [ -d "${SRC_DIR}/css" ]; then
        docker exec "${WEB_CONTAINER}" sh -lc "rm -rf '${target_dir}/css' && mkdir -p '${target_dir}'"
        docker cp "${SRC_DIR}/css" "${WEB_CONTAINER}:${target_dir}/css"
        docker exec "${WEB_CONTAINER}" sh -lc "find '${target_dir}/css' -type d -exec chmod 755 {} \\; && find '${target_dir}/css' -type f -exec chmod 644 {} \\;"
      fi
      if [ -d "${SRC_DIR}/js" ]; then
        docker exec "${WEB_CONTAINER}" sh -lc "rm -rf '${target_dir}/js' && mkdir -p '${target_dir}'"
        docker cp "${SRC_DIR}/js" "${WEB_CONTAINER}:${target_dir}/js"
        docker exec "${WEB_CONTAINER}" sh -lc "find '${target_dir}/js' -type d -exec chmod 755 {} \\; && find '${target_dir}/js' -type f -exec chmod 644 {} \\;"
      fi
      echo "已同步页面到 Docker 容器：${WEB_CONTAINER}:${target_html}"
    fi
  done
  docker cp "${SCRIPT_DIR}/nginx-static-cache.conf" "${WEB_CONTAINER}:/etc/nginx/conf.d/midscene-static-cache.conf"
  docker exec "${WEB_CONTAINER}" sh -lc "if [ -d /etc/nginx ]; then find /etc/nginx -type f \( -name '*.conf' -o -name 'nginx.conf' \) -print | while IFS= read -r f; do tmp=\"/tmp/nginx-conf.\$\$.tmp\"; sed 's/client_max_body_size[[:space:]][^;]*;/client_max_body_size ${NGINX_CLIENT_MAX_BODY_SIZE};/g' \"\$f\" > \"\$tmp\" && cat \"\$tmp\" > \"\$f\"; rm -f \"\$tmp\"; done; fi; mkdir -p /etc/nginx/conf.d; printf 'client_max_body_size ${NGINX_CLIENT_MAX_BODY_SIZE};\nabsolute_redirect off;\n' > /etc/nginx/conf.d/midscene-upload-size.conf && nginx -t" \
    && docker exec "${WEB_CONTAINER}" sh -lc "nginx -s reload 2>/dev/null || true" \
    && echo "已更新 Docker Nginx 上传上限：${NGINX_CLIENT_MAX_BODY_SIZE}" \
    || docker exec "${WEB_CONTAINER}" sh -lc "rm -f /etc/nginx/conf.d/midscene-upload-size.conf /etc/nginx/conf.d/midscene-static-cache.conf; nginx -t >/dev/null 2>&1 || true"
  docker exec "${WEB_CONTAINER}" sh -lc "nginx -s reload 2>/dev/null || true"
fi

if command -v nginx >/dev/null 2>&1 && [ -d "$(dirname "${NGINX_UPLOAD_LIMIT_CONF}")" ]; then
  if [ -d /etc/nginx ]; then
    find /etc/nginx -type f \( -name '*.conf' -o -name 'nginx.conf' \) -print | while IFS= read -r nginx_conf; do
      tmp_conf="$(mktemp)"
      sed "s/client_max_body_size[[:space:]][^;]*;/client_max_body_size ${NGINX_CLIENT_MAX_BODY_SIZE};/g" "${nginx_conf}" > "${tmp_conf}"
      cat "${tmp_conf}" > "${nginx_conf}"
      rm -f "${tmp_conf}"
    done
  fi
  printf 'client_max_body_size %s;\nabsolute_redirect off;\n' "${NGINX_CLIENT_MAX_BODY_SIZE}" > "${NGINX_UPLOAD_LIMIT_CONF}"
  install -m 0644 "${SCRIPT_DIR}/nginx-static-cache.conf" "${NGINX_STATIC_CACHE_CONF}"
  if nginx -t; then
    systemctl reload nginx 2>/dev/null || nginx -s reload 2>/dev/null || true
    echo "已更新宿主机 Nginx 上传上限：${NGINX_CLIENT_MAX_BODY_SIZE}"
  else
    rm -f "${NGINX_UPLOAD_LIMIT_CONF}" "${NGINX_STATIC_CACHE_CONF}"
    nginx -t >/dev/null 2>&1 || true
    echo "警告：宿主机 Nginx 上传上限配置校验失败，已回滚 ${NGINX_UPLOAD_LIMIT_CONF}"
  fi
fi

rm -rf "${APP_DIR}/ai_skills"
cp -R "${SRC_DIR}/ai_skills" "${APP_DIR}/ai_skills"
find "${APP_DIR}/ai_skills" -name "._*" -delete
chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/ai_skills"
find "${APP_DIR}/ai_skills" -type d -exec chmod 0755 {} \;
find "${APP_DIR}/ai_skills" -type f -exec chmod 0644 {} \;

# Stage the matching browser runner and optional unit templates. Workers stay opt-in.
bash "${SCRIPT_DIR}/install-delivery-assets.sh" "${APP_DIR}"

# Deploy task_server Python package
if [ -d "${SRC_DIR}/task_server" ]; then
  rm -rf "${APP_DIR}/task_server"
  cp -R "${SRC_DIR}/task_server" "${APP_DIR}/task_server"
  find "${APP_DIR}/task_server" -name "._*" -delete
  find "${APP_DIR}/task_server" -name ".DS_Store" -delete
  find "${APP_DIR}/task_server" -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/task_server"
  find "${APP_DIR}/task_server" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/task_server" -type f -exec chmod 0644 {} \;
fi

if [ -f "${SRC_DIR}/tools/failure_agent_acceptance.py" ]; then
  install -d -m 0755 "${APP_DIR}/tools"
  install -m 0644 "${SRC_DIR}/tools/failure_agent_acceptance.py" "${APP_DIR}/tools/failure_agent_acceptance.py"
fi

# Stdio runs independently with its own pinned npm dependencies.
if [ -f "${SRC_DIR}/scripts/week12_triage/review.py" ]; then
  install -d -m 0755 "${APP_DIR}/scripts/week12_triage"
  for item in review.py fixtures.py; do
    install -m 0644 "${SRC_DIR}/scripts/week12_triage/${item}" "${APP_DIR}/scripts/week12_triage/${item}"
  done
fi
if [ -f "${SRC_DIR}/scripts/week11_runner/recovery_drill.py" ]; then
  install -d -m 0755 "${APP_DIR}/scripts/week11_runner"
  install -m 0644 "${SRC_DIR}/scripts/week11_runner/recovery_drill.py" "${APP_DIR}/scripts/week11_runner/recovery_drill.py"
fi
if [ -f "${SRC_DIR}/schemas/run-result.json" ]; then
  install -d -m 0755 "${APP_DIR}/schemas"
  install -m 0644 "${SRC_DIR}/schemas/run-result.json" "${APP_DIR}/schemas/run-result.json"
fi
if [ -d "${SRC_DIR}/scripts/week10_mcp" ]; then
  mcp_dir="${APP_DIR}/scripts/week10_mcp"
  install -d -m 0755 "${mcp_dir}"
  mcp_install_deps=0
  if ! cmp -s "${SRC_DIR}/scripts/week10_mcp/package-lock.json" "${mcp_dir}/.installed-package-lock.json" || [ ! -f "${mcp_dir}/node_modules/@modelcontextprotocol/sdk/package.json" ]; then
    mcp_install_deps=1
  fi
  for item in server.mjs host.mjs qwen.mjs acceptance.mjs contract.test.mjs test-peer.mjs package.json package-lock.json README.md; do
    install -m 0644 "${SRC_DIR}/scripts/week10_mcp/${item}" "${mcp_dir}/${item}"
  done
  if [ "${mcp_install_deps}" -eq 1 ]; then
    (cd "${mcp_dir}" && npm ci --ignore-scripts --no-audit --no-fund && cp package-lock.json .installed-package-lock.json)
  fi
fi

# Keep the standalone Docker load Agent build context in the release directory.
if [ -d "${SRC_DIR}/load_agent" ]; then
  rm -rf "${APP_DIR}/load_agent"
  cp -R "${SRC_DIR}/load_agent" "${APP_DIR}/load_agent"
  find "${APP_DIR}/load_agent" -name "._*" -delete
  find "${APP_DIR}/load_agent" -name ".DS_Store" -delete
  find "${APP_DIR}/load_agent" -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
  find "${APP_DIR}/load_agent" -type f \( -name "credential.json" -o -name ".env" \) -delete
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/load_agent"
  find "${APP_DIR}/load_agent" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/load_agent" -type f -exec chmod 0644 {} \;
fi

if [ ! -x "${VENV_DIR}/bin/python" ]; then
  echo "正在创建应用 Python 虚拟环境：${VENV_DIR}"
  python3 -m venv --system-site-packages "${VENV_DIR}"
fi
"${VENV_DIR}/bin/python" -m pip install \
  --disable-pip-version-check \
  --no-input \
  -r "${APP_DIR}/requirements-api-testing.txt"
"${VENV_DIR}/bin/python" -c 'import yaml; print("Task Python PyYAML:", yaml.__version__)'

# Deploy css/ and js/ frontend assets
if [ -d "${SRC_DIR}/css" ]; then
  rm -rf "${APP_DIR}/css"
  cp -R "${SRC_DIR}/css" "${APP_DIR}/css"
  find "${APP_DIR}/css" -name "._*" -delete
  find "${APP_DIR}/css" -name ".DS_Store" -delete
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/css"
  find "${APP_DIR}/css" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/css" -type f -exec chmod 0644 {} \;
fi
if [ -d "${SRC_DIR}/js" ]; then
  rm -rf "${APP_DIR}/js"
  cp -R "${SRC_DIR}/js" "${APP_DIR}/js"
  find "${APP_DIR}/js" -name "._*" -delete
  find "${APP_DIR}/js" -name ".DS_Store" -delete
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/js"
  find "${APP_DIR}/js" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/js" -type f -exec chmod 0644 {} \;
fi

# Deploy docs/
if [ -d "${SRC_DIR}/docs" ]; then
  rm -rf "${APP_DIR}/docs"
  cp -R "${SRC_DIR}/docs" "${APP_DIR}/docs"
  find "${APP_DIR}/docs" -name "._*" -delete
  find "${APP_DIR}/docs" -name ".DS_Store" -delete
  chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/docs"
  find "${APP_DIR}/docs" -type d -exec chmod 0755 {} \;
  find "${APP_DIR}/docs" -type f -exec chmod 0644 {} \;
fi

# Deploy task baseline cases
for dir in "server-tasks" "server-tasks-all"; do
  if [ -d "${SRC_DIR}/${dir}" ]; then
    rm -rf "${APP_DIR}/${dir}"
    cp -R "${SRC_DIR}/${dir}" "${APP_DIR}/${dir}"
    find "${APP_DIR}/${dir}" -name "._*" -delete
    find "${APP_DIR}/${dir}" -name ".DS_Store" -delete
    chown -R "${USER_NAME}:${GROUP_NAME}" "${APP_DIR}/${dir}" 2>/dev/null || true
    find "${APP_DIR}/${dir}" -type d -exec chmod 0755 {} \;
    find "${APP_DIR}/${dir}" -type f -exec chmod 0644 {} \;
    echo "已部署任务用例到 ${APP_DIR}/${dir}"
  fi
done

for dir in \
  /opt/midscene-tasks \
  /opt/midscene-reports \
  /opt/midscene-learning \
  /opt/midscene-assets \
  /opt/midscene-cases \
  /opt/midscene-generate-jobs \
  /opt/midscene-knowledge
do
  install -d -m 0755 -o "${USER_NAME}" -g "${GROUP_NAME}" "$dir"
done


# Deploy AI Gateway used by /ai-gateway/ reverse proxy. Keep .env and existing router configs.
AI_GATEWAY_DIR="${AI_GATEWAY_DIR:-/opt/ai-gateway}"
if [ -d "${SRC_DIR}/ai-gateway" ]; then
  echo "同步 AI Gateway 到 ${AI_GATEWAY_DIR} ..."
  install -d -m 0755 "${AI_GATEWAY_DIR}"
  for item in server.js gateway-auth.js native-video-upload.js package.json package-lock.json README.md prompts validators agent agent-assets; do
    if [ -e "${SRC_DIR}/ai-gateway/${item}" ]; then
      rm -rf "${AI_GATEWAY_DIR:?}/${item}"
      cp -R "${SRC_DIR}/ai-gateway/${item}" "${AI_GATEWAY_DIR}/${item}"
    fi
  done
  install -d -m 0755 "${AI_GATEWAY_DIR}/config"
  for cfg in providers.json model-router.json agent-whitelist.json; do
    if [ -f "${SRC_DIR}/ai-gateway/config/${cfg}" ] && [ ! -f "${AI_GATEWAY_DIR}/config/${cfg}" ]; then
      install -m 0644 "${SRC_DIR}/ai-gateway/config/${cfg}" "${AI_GATEWAY_DIR}/config/${cfg}"
    fi
  done
  find "${AI_GATEWAY_DIR}" -name "._*" -delete
  find "${AI_GATEWAY_DIR}" -name ".DS_Store" -delete
  if command -v npm >/dev/null 2>&1 && [ -f "${AI_GATEWAY_DIR}/package.json" ]; then
    (cd "${AI_GATEWAY_DIR}" && npm install --omit=dev)
  else
    echo "警告：未检测到 npm，跳过 AI Gateway 依赖安装"
  fi
  if command -v pm2 >/dev/null 2>&1; then
    if [ -z "${AI_GATEWAY_HOST:-}" ]; then
      AI_GATEWAY_HOST="127.0.0.1"
      if command -v docker >/dev/null 2>&1 && docker inspect "${WEB_CONTAINER}" >/dev/null 2>&1; then
        web_network_mode="$(docker inspect -f '{{.HostConfig.NetworkMode}}' "${WEB_CONTAINER}")"
        if [ "${web_network_mode}" != "host" ]; then
          AI_GATEWAY_HOST="0.0.0.0"
          echo "容器反向代理需要访问主机 AI 网关：外部请求已强制验证登录，请限制 8090 端口只允许可信代理访问。"
        fi
      fi
    fi
    if pm2 describe ai-gateway >/dev/null 2>&1; then
      env PORT="${AI_GATEWAY_PORT}" AI_GATEWAY_HOST="${AI_GATEWAY_HOST}" AI_GATEWAY_AUTH_BASE_URL="${AI_GATEWAY_AUTH_BASE_URL}" pm2 restart ai-gateway --update-env
    else
      (cd "${AI_GATEWAY_DIR}" && env PORT="${AI_GATEWAY_PORT}" AI_GATEWAY_HOST="${AI_GATEWAY_HOST}" AI_GATEWAY_AUTH_BASE_URL="${AI_GATEWAY_AUTH_BASE_URL}" pm2 start server.js --name ai-gateway --update-env)
    fi
    pm2 save || true
  else
    echo "提示：未检测到 pm2，请手动启动 AI Gateway：cd ${AI_GATEWAY_DIR} && node server.js"
  fi
fi

if [ ! -f "${ENV_FILE}" ]; then
  install -m 0600 -o root -g root "${SCRIPT_DIR}/midscene.env.example" "${ENV_FILE}"
  sed -i.bak "s/^export PORT=.*/export PORT='${PORT}'/" "${ENV_FILE}" || true
  rm -f "${ENV_FILE}.bak"
  echo "已创建 ${ENV_FILE}，请先填写 DASHSCOPE_API_KEY、Sonic 等配置后再启动服务"
else
  chmod 0600 "${ENV_FILE}"
fi

ensure_env_default() {
  local key="$1"
  local value="$2"
  if ! grep -q "^export ${key}=" "${ENV_FILE}"; then
    printf "export %s='%s'\n" "${key}" "${value}" >> "${ENV_FILE}"
  fi
}

set_env_value() {
  local key="$1"
  local value="$2"
  if grep -q "^export ${key}=" "${ENV_FILE}"; then
    sed -i.bak "s|^export ${key}=.*|export ${key}='${value}'|" "${ENV_FILE}"
    rm -f "${ENV_FILE}.bak"
  else
    printf "export %s='%s'\n" "${key}" "${value}" >> "${ENV_FILE}"
  fi
}

upgrade_env_default_if_old() {
  local key="$1"
  local value="$2"
  local old_values_regex="$3"
  if grep -Eq "^export ${key}='?(${old_values_regex})'?$" "${ENV_FILE}"; then
    sed -i.bak "s|^export ${key}=.*|export ${key}='${value}'|" "${ENV_FILE}" || true
    rm -f "${ENV_FILE}.bak"
  fi
}

ensure_env_default "AI_SKILLS_DIR" "${APP_DIR}/ai_skills"
if [ -n "${RELEASE_REVISION}" ]; then
  if ! [[ "${RELEASE_REVISION}" =~ ^[0-9a-f]{7,40}$ ]]; then
    echo "RELEASE_REVISION 必须是 7 到 40 位十六进制 Git 提交号" >&2
    exit 2
  fi
  set_env_value "TASK_RELEASE_REVISION" "${RELEASE_REVISION}"
fi
ensure_env_default "API_TESTING_ENABLED" "0"
ensure_env_default "API_TESTING_DATABASE_URL" ""
ensure_env_default "API_TESTING_REDIS_URL" "redis://127.0.0.1:6379/0"
ensure_env_default "API_TESTING_SECRET_KEY" ""
ensure_env_default "API_TESTING_QUEUE" "api-testing"
upgrade_env_default_if_old "PORT" "8091" "8088"
ensure_env_default "TASK_MAX_BODY_SIZE" "67108864"
ensure_env_default "TASK_MAX_UPLOAD_BODY_SIZE" "314572800"
ensure_env_default "FIGMA_PARSE_LIMIT" "80"
ensure_env_default "FIGMA_REFERENCE_LIMIT" "36"
ensure_env_default "FIGMA_MAX_REFERENCE_LIMIT" "72"
ensure_env_default "FIGMA_VISUAL_IMAGE_LIMIT" "40"
ensure_env_default "FIGMA_IMAGE_WORKERS" "4"
ensure_env_default "FIGMA_MIN_RELEVANCE_SCORE" "5"
ensure_env_default "FIGMA_AUTO_SAVE_MIN_RELEVANCE" "5"
ensure_env_default "MIDSCENE_AI_VISION_IMAGE_LIMIT" "40"
ensure_env_default "MIDSCENE_MINDMAP_VISUAL_BATCH_SIZE" "1"
ensure_env_default "MIDSCENE_MINDMAP_VISUAL_TIMEOUT_SECONDS" "90"
ensure_env_default "MIDSCENE_MINDMAP_VISUAL_TOTAL_BUDGET_SECONDS" "360"
ensure_env_default "MIDSCENE_AI_CHAT_TIMEOUT_SECONDS" "480"
ensure_env_default "MIDSCENE_AI_CHAT_RETRY_COUNT" "1"
ensure_env_default "MIDSCENE_AI_MAX_RESPONSE_BYTES" "16777216"
ensure_env_default "API_TESTING_AI_MAX_RESPONSE_BYTES" "16777216"
ensure_env_default "MIDSCENE_KNOWLEDGE_HTTP_MAX_RESPONSE_BYTES" "16777216"
ensure_env_default "MIDSCENE_AUTOMATION_FILTER_TIMEOUT_SECONDS" "150"
ensure_env_default "MIDSCENE_COVERAGE_MODEL_WHEN_LOCAL_OK" "0"
ensure_env_default "MIDSCENE_YAML_BASELINE_CACHE_TTL_SECONDS" "600"
ensure_env_default "MIDSCENE_YAML_BASELINE_CACHE_MAX_FILES" "1200"
ensure_env_default "MIDSCENE_YAML_BASELINE_CACHE_PATH" "/opt/midscene-tasks/cache/yaml-baseline-cache.json"
upgrade_env_default_if_old "MIDSCENE_YAML_BASELINE_CACHE_PATH" "/opt/midscene-tasks/cache/yaml-baseline-cache.json" "/opt/midscene-learning/cache/yaml-baseline-cache.json"
ensure_env_default "MIDSCENE_REPORT_RETENTION_DAYS" "14"
ensure_env_default "MIDSCENE_REPORT_RETENTION_MIN_KEEP" "200"
ensure_env_default "MIDSCENE_REPORT_CLEANUP_INTERVAL_SECONDS" "86400"
ensure_env_default "MIDSCENE_REPORT_CLEANUP_ON_STARTUP" "1"
ensure_env_default "MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_SECONDS" "1800"
ensure_env_default "MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_PER_JOB_SECONDS" "900"
ensure_env_default "MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_MAX_SECONDS" "7200"
ensure_env_default "MIDSCENE_AGENT_GENERATE_YAML_TIMEOUT_SECONDS" "900"
ensure_env_default "MIDSCENE_AGENT_WORKERS" "2"
ensure_env_default "MIDSCENE_AGENT_QUEUE_SIZE" "8"
ensure_env_default "MIDSCENE_AGENT_GENERATED_RUNNER_SMOKE_LIMIT" "3"
ensure_env_default "MIDSCENE_AGENT_GENERATED_RUNNER_FIRST_SMOKE_LIMIT" "3"
ensure_env_default "MIDSCENE_AGENT_GENERATED_RUNNER_EXPAND_LIMIT" "5"
ensure_env_default "MIDSCENE_AGENT_GENERATED_RUNNER_EXPAND_BATCH_LIMIT" "5"
upgrade_env_default_if_old "MIDSCENE_AGENT_GENERATE_YAML_TIMEOUT_SECONDS" "900" "7200|3600|1800"
upgrade_env_default_if_old "MIDSCENE_AGENT_GENERATED_RUNNER_SMOKE_LIMIT" "3" "8"
upgrade_env_default_if_old "MIDSCENE_AGENT_GENERATED_RUNNER_EXPAND_LIMIT" "5" "30"
upgrade_env_default_if_old "MIDSCENE_AGENT_GENERATED_RUNNER_EXPAND_BATCH_LIMIT" "5" "16"
upgrade_env_default_if_old "MIDSCENE_AUTOMATION_FILTER_TIMEOUT_SECONDS" "150" "90"
ensure_env_default "SONIC_TASK_CALLBACK_GRACE_SECONDS" "180"
ensure_env_default "MIDSCENE_SONIC_MAX_RESPONSE_BYTES" "16777216"
ensure_env_default "SONIC_MEMORY_CACHE_MAX_BYTES" "33554432"

upgrade_env_default_if_old "FIGMA_PARSE_LIMIT" "80" "20|40|60"
upgrade_env_default_if_old "FIGMA_REFERENCE_LIMIT" "36" "12|24"
upgrade_env_default_if_old "FIGMA_MAX_REFERENCE_LIMIT" "72" "24|32|48"
upgrade_env_default_if_old "FIGMA_VISUAL_IMAGE_LIMIT" "40" "16|24"
upgrade_env_default_if_old "MIDSCENE_AI_VISION_IMAGE_LIMIT" "40" "16|24"
upgrade_env_default_if_old "MIDSCENE_MINDMAP_VISUAL_BATCH_SIZE" "1" "2|4|8"
upgrade_env_default_if_old "MIDSCENE_MINDMAP_VISUAL_TIMEOUT_SECONDS" "90" "120"
upgrade_env_default_if_old "MIDSCENE_MINDMAP_VISUAL_TOTAL_BUDGET_SECONDS" "360" "300"
upgrade_env_default_if_old "TASK_MAX_BODY_SIZE" "67108864" "20971520|52428800|83886080|125829120|314572800"
upgrade_env_default_if_old "TASK_MAX_UPLOAD_BODY_SIZE" "314572800" "83886080|125829120"
ensure_env_default "TASK_MAX_CONCURRENT_REQUESTS" "64"
ensure_env_default "TASK_MAX_CONCURRENT_LARGE_REQUESTS" "2"
ensure_env_default "TASK_LARGE_REQUEST_THRESHOLD" "8388608"
ensure_env_default "TASK_BACKGROUND_WORKERS" "2"
ensure_env_default "TASK_BACKGROUND_QUEUE_SIZE" "8"
ensure_env_default "TASK_MEMORY_WARN_MB" "1536"
ensure_env_default "TASK_MEMORY_MONITOR_INTERVAL_SECONDS" "60"
ensure_env_default "TASK_AUTH_DB" "/opt/midscene-auth/identity.sqlite3"
identity_db="$(sed -n "s/^export TASK_AUTH_DB=['\"]\{0,1\}\([^'\"]*\)['\"]\{0,1\}$/\1/p" "${ENV_FILE}" | tail -n 1)"
identity_db="${identity_db:-/opt/midscene-auth/identity.sqlite3}"
if [[ "${identity_db}" != /* ]]; then
  echo "TASK_AUTH_DB 必须使用绝对路径" >&2
  exit 1
fi
identity_db="$(realpath -m -- "${identity_db}")"
identity_app_dir="$(realpath -m -- "${APP_DIR}")"
identity_src_dir="$(realpath -m -- "${SRC_DIR}")"
case "${identity_db}" in
  "${identity_app_dir}"|"${identity_app_dir}"/*|"${identity_src_dir}"|"${identity_src_dir}"/*)
    echo "身份数据库不能放在发布目录内：请把 TASK_AUTH_DB 配置到独立持久目录" >&2
    exit 1 ;;
esac
identity_dir="$(dirname "${identity_db}")"
if [ ! -d "${identity_dir}" ]; then
  install -d -m 0700 -o "${USER_NAME}" -g "${GROUP_NAME}" "${identity_dir}"
fi
if ! runuser -u "${USER_NAME}" -- test -w "${identity_dir}"; then
  echo "身份目录不可写：${identity_dir}，请授权 ${USER_NAME} 后重新部署" >&2
  exit 1
fi
echo "账号与权限数据保存在 ${identity_db}，后续发布不会覆盖；首次分发个人密码前请启用 HTTPS。"
ensure_env_default "MIDSCENE_YAML_VISUAL_BATCH_SIZE" "4"
ensure_env_default "MIDSCENE_YAML_VISUAL_TIMEOUT_SECONDS" "900"
ensure_env_default "MIDSCENE_YAML_VISUAL_TOTAL_BUDGET_SECONDS" "3600"
upgrade_env_default_if_old "MIDSCENE_YAML_VISUAL_BATCH_SIZE" "4" "8"
upgrade_env_default_if_old "MIDSCENE_YAML_VISUAL_TIMEOUT_SECONDS" "900" "600"
upgrade_env_default_if_old "MIDSCENE_YAML_VISUAL_TOTAL_BUDGET_SECONDS" "3600" "5400"

if [ -z "${API_TESTING_ENABLED+x}" ]; then
  API_TESTING_ENABLED="$(sed -n "s/^export API_TESTING_ENABLED=['\"]\{0,1\}\([^'\"]*\)['\"]\{0,1\}$/\1/p" "${ENV_FILE}" | tail -n 1)"
fi
API_TESTING_ENABLED="${API_TESTING_ENABLED:-0}"
API_TESTING_ENABLED_NORMALIZED="$(printf '%s' "${API_TESTING_ENABLED}" | tr '[:upper:]' '[:lower:]')"
case "${API_TESTING_ENABLED_NORMALIZED}" in
  1|true|yes|on) API_TESTING_ENABLED="1" ;;
  *) API_TESTING_ENABLED="0" ;;
esac
export API_TESTING_ENABLED

install -m 0644 "${SCRIPT_DIR}/midscene-task.service" "${SERVICE_FILE}"
worker_service_tmp="$(mktemp)"
render_api_worker_unit > "${worker_service_tmp}"
install -m 0644 "${worker_service_tmp}" "${WORKER_SERVICE_FILE}"
rm -f "${worker_service_tmp}"
scheduler_service_tmp="$(mktemp)"
render_api_scheduler_unit > "${scheduler_service_tmp}"
install -m 0644 "${scheduler_service_tmp}" "${SCHEDULER_SERVICE_FILE}"
rm -f "${scheduler_service_tmp}"
install -d -m 0755 "${SERVICE_OVERRIDE_DIR}"
install -d -m 0755 "${WORKER_SERVICE_OVERRIDE_DIR}"
install -d -m 0755 "${SCHEDULER_SERVICE_OVERRIDE_DIR}"
printf '%s\n' \
  '[Service]' \
  'ExecStart=' \
  "ExecStart=${VENV_DIR}/bin/python -m task_server" \
  > "${SERVICE_OVERRIDE_DIR}/api-testing-venv.conf"
printf '%s\n' \
  '[Service]' \
  'MemoryAccounting=true' \
  "MemoryHigh=${TASK_SERVICE_MEMORY_HIGH}" \
  "MemoryMax=${TASK_SERVICE_MEMORY_MAX}" \
  "TasksMax=${TASK_SERVICE_TASKS_MAX}" \
  'OOMPolicy=stop' \
  > "${SERVICE_OVERRIDE_DIR}/resource-guard.conf"
printf '%s\n' \
  '[Service]' \
  'MemoryAccounting=true' \
  "MemoryHigh=${API_WORKER_MEMORY_HIGH}" \
  "MemoryMax=${API_WORKER_MEMORY_MAX}" \
  'TasksMax=128' \
  'OOMPolicy=stop' \
  > "${WORKER_SERVICE_OVERRIDE_DIR}/resource-guard.conf"
printf '%s\n' \
  '[Service]' \
  'MemoryAccounting=true' \
  "MemoryMax=${API_SCHEDULER_MEMORY_MAX}" \
  'TasksMax=64' \
  'OOMPolicy=stop' \
  > "${SCHEDULER_SERVICE_OVERRIDE_DIR}/resource-guard.conf"
systemctl daemon-reload
systemctl enable midscene-task.service

if [ "${API_TESTING_ENABLED}" = "1" ]; then
  "${APP_DIR}/deploy/api-testing-migrate.sh"
  systemctl enable midscene-api-worker.service
  systemctl enable midscene-api-scheduler.service
  systemctl restart midscene-task.service
  systemctl restart midscene-api-worker.service
  systemctl restart midscene-api-scheduler.service
else
  systemctl disable --now midscene-api-worker.service >/dev/null 2>&1 || true
  systemctl disable --now midscene-api-scheduler.service >/dev/null 2>&1 || true
  systemctl restart midscene-task.service
fi

echo "部署文件已安装到 ${APP_DIR}"
echo "配置文件：${ENV_FILE}"
echo "API 测试：${API_TESTING_ENABLED}（0=关闭，1=启用）"
echo "检查：curl http://127.0.0.1:${PORT}/api/health"
