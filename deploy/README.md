# Server Deployment

Local accounts and configurable access are documented in
[Local Identity Operations](../docs/local-identity-operations.md), including
first administrator migration, HTTPS requirements, persistent SQLite backup,
emergency password recovery, and UI/API scope limitations. Account data belongs
in `/opt/midscene-auth`, never inside a release directory.

This deployment package publishes the complete Task platform:

- `midscene-upload.py`: Python Task service and API.
- `task-manager.html`: web console served by the Python service at `/` and `/task-manager.html`.
- `sonic-midscene-task-runner.groovy`: Sonic bridge script returned by `/api/sonic/bridge-groovy`.
- `/www/html/task-manager.html`: optional Nginx static web copy for port 80 access.
- `ai_skills/`: Qwen skill prompts, schemas, and eval fixtures.
- `/opt/midscene-*`: runtime data directories for tasks, reports, assets, generated cases, jobs, learning records, and page knowledge.

## Recommended Layout

```text
/opt/midscene-task-platform/
  midscene-upload.py
  task-manager.html
  sonic-midscene-task-runner.groovy
  ai_skills/
/www/html/
  task-manager.html
/opt/midscene.env
/opt/midscene-tasks/
/opt/midscene-reports/
/opt/midscene-learning/
/opt/midscene-assets/
/opt/midscene-cases/
/opt/midscene-generate-jobs/
/opt/midscene-knowledge/
```

## Existing `/opt` Flat Layout

If the server already has files directly under `/opt`, keep the runtime
directories and move only the application code into `/opt/midscene-task-platform`.

Existing runtime directories can stay where they are:

```text
/opt/midscene-assets/
/opt/midscene-cases/
/opt/midscene-generate-jobs/
/opt/midscene-knowledge/
/opt/midscene-learning/
/opt/midscene-reports/
/opt/midscene-tasks/
```

The server must also have these application files after deployment:

```text
/opt/midscene-task-platform/midscene-upload.py
/opt/midscene-task-platform/task-manager.html
/opt/midscene-task-platform/sonic-midscene-task-runner.groovy
/opt/sonic-midscene-task-runner.groovy
/opt/midscene-task-platform/ai_skills/
/www/html/task-manager.html
```

`midscene-upload.py` serves `task-manager.html` from the same directory as the
Python file. Skills are loaded from `AI_SKILLS_DIR`, which should point to
`/opt/midscene-task-platform/ai_skills`.

If your current web root is `/www/html`, keep using it for the visible page.
The install script copies `task-manager.html` there when the directory exists.
Because the page calls `API_BASE = '/api'`, the same public host and port that
serves `task-manager.html` must also serve `/api/`. In the standard layout,
Nginx or the Sonic reports container owns public `8088`, while the Python Task
service listens on local `8091`; `/api/` must proxy to `127.0.0.1:8091`.

## Install

Run from the project root on the server:

```bash
sudo bash deploy/install-server.sh
sudo vim /opt/midscene.env
sudo systemctl restart midscene-task
```

If you are packaging from a local development machine:

```bash
bash deploy/package-server.sh
scp dist/midscene-task-platform-*.tar.gz <user>@<server>:/tmp/
ssh <user>@<server>
cd /tmp
tar -xzf midscene-task-platform-*.tar.gz
cd midscene-task-platform
sudo bash deploy/install-server.sh
sudo vim /opt/midscene.env
sudo systemctl restart midscene-task
```

For one-command release from a local development machine:

```bash
bash deploy/release-server.sh root@<server>
```

The release script runs local static and visual checks, builds a fresh package,
uploads it to `/tmp`, installs it on the server, restarts `midscene-task`, and
checks `/api/health`. Useful options:

```bash
SSH_PORT=2222 bash deploy/release-server.sh root@<server>
RUN_TESTS=0 bash deploy/release-server.sh root@<server>
HEALTH_URLS="http://127.0.0.1:8088/api/health http://127.0.0.1:8091/api/health" bash deploy/release-server.sh root@<server>
```

At minimum, configure:

- `MIDSCENE_RUNNER_TOKEN`
- `DASHSCOPE_API_KEY`
- Sonic connection variables if Sonic integration is required.
- `APP_PACKAGE` for the default tested app.

### AgileTC Read-Only Authentication

Test-report case metadata can use a read-only AgileTC access token. Keep the
value only in `/opt/midscene.env`:

```bash
export CASE_PLATFORM_AUTH_REQUIRED='true'
export CASE_PLATFORM_BASE_URL='https://<agiletc-host>'
export CASE_PLATFORM_ACCESS_TOKEN='<read-only-access-token>'
export CASE_PLATFORM_TOKEN_HEADER='Authorization'
export CASE_PLATFORM_TOKEN_PREFIX='Bearer'
```

If AgileTC requires the Authenticator code during login, configure a dedicated
read-only service account instead of a short-lived access token:

```bash
export CASE_PLATFORM_AUTH_REQUIRED='true'
export CASE_PLATFORM_BASE_URL='https://<agiletc-host>'
export CASE_PLATFORM_USERNAME='<read-only-service-account>'
export CASE_PLATFORM_PASSWORD='<service-account-password>'
export CASE_PLATFORM_TOTP_SECRET='<rotated-base32-secret>'
export CASE_PLATFORM_LOGIN_PATH='/api/user/login'
export CASE_PLATFORM_MFA_VERIFY_PATH='/api/user/mfa/verify'
export CASE_PLATFORM_TOTP_FIELD='code'
```

The customized AgileTC login is a two-step flow: `POST /api/user/login` sends
only the username and password and returns a one-time `mfaToken`; then
`POST /api/user/mfa/verify` sends that token with the current TOTP `code` and
establishes the Cookie session. The service account needs only those two login
routes plus `GET /api/case/list*` and `GET /api/case/detail*`. Do not grant case
mutation, record, user, or administration permissions. Rotate any TOTP seed
that has been shared in screenshots or chat before production use.

Authenticated access always rejects plain HTTP. If the current AgileTC is
reachable only over HTTP, add a trusted HTTPS endpoint at its Nginx, ELB, or
same-host reverse proxy before configuring the access token or TOTP account.

After changing authentication settings, restart the Task service so its cached
AgileTC session is rebuilt:

```bash
sudo systemctl restart midscene-task
```

If AI Gateway is deployed separately on the same server, configure:

```bash
export HIGHWAY_API_KEY='your_highway_api_key'
export QWEN_API_KEY='your_dashscope_api_key'
```

AI Gateway channels and Qwen's separately managed model are configured in
`/opt/ai-gateway/config/providers.json`. Non-Qwen OpenAI-compatible model IDs
are discovered from each upstream `/models` API; capability routing is
configured in `/opt/ai-gateway/config/model-router.json`.
API keys stay in `.env` or systemd environment only.

Report retention defaults are appended automatically during install when missing:

```bash
export TASK_MAX_BODY_SIZE='67108864'
export TASK_MAX_UPLOAD_BODY_SIZE='314572800'
export TASK_MAX_CONCURRENT_REQUESTS='64'
export TASK_MAX_CONCURRENT_LARGE_REQUESTS='2'
export TASK_BACKGROUND_WORKERS='2'
export TASK_BACKGROUND_QUEUE_SIZE='8'
export TASK_MEMORY_WARN_MB='1536'
export MIDSCENE_AI_CHAT_TIMEOUT_SECONDS='480'
export MIDSCENE_AI_CHAT_RETRY_COUNT='1'
export MIDSCENE_COVERAGE_MODEL_WHEN_LOCAL_OK='0'
export MIDSCENE_REPORT_RETENTION_DAYS='14'
export MIDSCENE_REPORT_RETENTION_MIN_KEEP='200'
export MIDSCENE_REPORT_CLEANUP_INTERVAL_SECONDS='86400'
export MIDSCENE_REPORT_CLEANUP_ON_STARTUP='1'
export MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_SECONDS='1800'
export MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_PER_JOB_SECONDS='900'
export MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_MAX_SECONDS='7200'
export SONIC_TASK_CALLBACK_GRACE_SECONDS='180'
```

`TASK_MAX_BODY_SIZE` applies to JSON and base64 chunk requests. The legacy raw
report endpoint keeps the 300 MiB upload allowance but streams directly to disk.
AI generation, Figma parsing, mind-map generation, repair, regeneration, and retry
share a persisted background queue. Two jobs run at once and eight wait by
default; a full queue returns HTTP 503 and leaves an explicit failed job record.
Legacy synchronous AI/Figma endpoints share the same two execution slots and
cannot bypass this limit. `/api/health` reports the running, queued, capacity,
active heavy-work, and rejected counts.
The installer also writes `/etc/systemd/system/midscene-task.service.d/resource-guard.conf`
with `MemoryHigh=2G`, `MemoryMax=3G`, and `TasksMax=256`. Override these defaults
for a different host only when running the installer:

```bash
TASK_SERVICE_MEMORY_HIGH=2G TASK_SERVICE_MEMORY_MAX=3G \
  TASK_SERVICE_TASKS_MAX=256 bash deploy/update-main-server.sh
```

Platform deployment does not stop or restart a running Sonic container. Every
deployment now applies `restart=unless-stopped` to existing Sonic containers so
Eureka and the other services recover after a future abnormal process exit. The
policy update does not start a container that was already stopped before the
deployment. To apply the same policy manually without deploying:

```bash
bash deploy/configure-sonic-restart.sh
```

To also start Sonic containers that are already stopped, use the explicit form:

```bash
bash deploy/configure-sonic-restart.sh --start-stopped
```

The task service, API worker, and scheduler have independent systemd memory
limits. External Sonic, AI Gateway, DashScope, and Figma responses are bounded
before JSON decoding; the Sonic in-process cache also has a byte budget. The
defaults written to `/opt/midscene.env` are:

```bash
MIDSCENE_AGENT_WORKERS=2
MIDSCENE_AGENT_QUEUE_SIZE=8
MIDSCENE_AI_MAX_RESPONSE_BYTES=16777216
API_TESTING_AI_MAX_RESPONSE_BYTES=16777216
MIDSCENE_KNOWLEDGE_HTTP_MAX_RESPONSE_BYTES=16777216
MIDSCENE_SONIC_MAX_RESPONSE_BYTES=16777216
SONIC_MEMORY_CACHE_MAX_BYTES=33554432
```

AI generation uses `MIDSCENE_AI_CHAT_TIMEOUT_SECONDS` for each Qwen/DashScope
request and retries `MIDSCENE_AI_CHAT_RETRY_COUNT` times when the model read
operation times out. Failed generation jobs keep a structured `error_detail`
with the failed stage and handling suggestion for the Task page.
`MIDSCENE_COVERAGE_MODEL_WHEN_LOCAL_OK=0` skips the extra coverage-auditor
model call when local coverage audit already passes and the generated case count
reaches the minimum target. Set it to `1` only when you want stricter but slower
model review every time.

The Task service uses the same cleanup policy for the page action
`配置 -> Midscene 报告清理` and for the background cleanup thread. The policy only
removes old local Midscene HTML reports and stale upload chunks; Sonic original
reports are not deleted.

Agent Runner 调试模式会先创建本地 Runner job，再等待报告回传。等待窗口默认
单条 1800 秒，多条按每条额外 900 秒递增，最多 7200 秒；可用
`MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_SECONDS`、
`MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_PER_JOB_SECONDS` 和
`MIDSCENE_AGENT_RUNNER_JOB_WAIT_TIMEOUT_MAX_SECONDS` 调整。执行期间 Agent 时间线会持续写入
job 完成/失败/运行中数量，避免页面看起来卡在 RUN_SONIC。

Sonic 测试套完成后，如果 Sonic 原始结果已结束但 Task 平台仍缺少少量用例回调，
服务会在 `SONIC_TASK_CALLBACK_GRACE_SECONDS` 窗口内继续等待回调收齐后再发送唯一飞书汇总。
默认 180 秒，用来避免先收到一条“通过/告警”汇总、随后又因迟到回调再收到一条“失败”汇总。
如果等待窗口结束后 Sonic 原始报告明确为通过，且 Task 平台已收到的回调里没有失败或告警，
缺失的桥接回调只作为回传提示，不再把测试结论降级为告警。

## Verify

```bash
curl http://127.0.0.1:8088/api/health
curl "http://127.0.0.1:8088/api/reports/cleanup?dry_run=1"
curl -I http://127.0.0.1:8088/task-manager.html
sudo journalctl -u midscene-task -f
```

`/api/health` should include:

```json
{
  "paths": {
    "ai_skills": {
      "ready": true,
      "missing_prompts": [],
      "missing_schemas": []
    }
  }
}
```

## Windows Runner Service

### 2026-08-31 TLS certificate verification correction

Both desktop Runner scripts now keep Node's default TLS certificate verification
instead of injecting `NODE_TLS_REJECT_UNAUTHORIZED=0`. This affects HTTPS calls
made by the Midscene subprocess, not the platform's separate HTTP listener.
The default Runner version is `2026.08.31-qwen3.7-result-retry-v1-tls`.

After all Runner jobs finish, copy the matching script to the existing Runner
workspace. On Windows, restart only the existing Runner service from an
Administrator PowerShell (use the installed service name if customized):

```powershell
Restart-Service -Name MidsceneWindowsRunner
Get-Service -Name MidsceneWindowsRunner
```

On Mac, stop the existing Runner process after its jobs finish, replace
`mac-midscene-runner.py`, and start it with the same configured launcher. Do not
start a second Runner using the same Runner ID.

An explicitly configured `NODE_TLS_REJECT_UNAUTHORIZED=0` is still inherited;
remove it from the Runner service environment to enable verification. If your
organization uses a private CA, configure `NODE_EXTRA_CA_CERTS` to the trusted
PEM CA file and restart that Runner. Do not work around certificate errors by
disabling verification. Verify the reported Runner version, then run one harmless
case and check that the Node insecure-TLS warning is absent and the model call
succeeds. Updating the Task server alone does not update a running desktop Runner.

### Installation and service management

Use NSSM to run `windows-midscene-runner.py` as an auto-starting Windows
service. Directly wrapping Python with `sc.exe` is not recommended because the
process does not implement the Windows service protocol.

On the server, check the runner token:

```bash
grep '^export MIDSCENE_RUNNER_TOKEN=' /opt/midscene.env
```

On the Windows runner machine, copy these files into `D:\sonic\midscene_run`:

```text
windows-midscene-runner.py
install-windows-runner-service.ps1
nssm.exe
```

Then open PowerShell as Administrator:

```powershell
cd D:\sonic\midscene_run
Set-ExecutionPolicy -Scope Process Bypass
.\install-windows-runner-service.ps1 `
  -RunnerToken "replace-with-/opt/midscene.env-token" `
  -Workspace "D:\sonic\midscene_run" `
  -TaskServer "http://101.34.197.12:8088" `
  -RunnerId "win-runner-01" `
  -AdbBin "C:\Program Files\platform-tools\adb.exe" `
  -MidsceneBin "C:\Users\gfd\AppData\Roaming\npm\midscene.cmd"
```

Common operations:

```powershell
.\install-windows-runner-service.ps1 -Action status
.\install-windows-runner-service.ps1 -Action restart
.\install-windows-runner-service.ps1 -Action remove
Get-Content D:\sonic\midscene_run\logs\windows-runner.out.log -Wait
Get-Content D:\sonic\midscene_run\logs\windows-runner.err.log -Wait
```

After the service starts, the Task page Runner status should show:

- `last_seen` updated within 60 seconds.
- `runner_version=2026.07.26-qwen3.7-result-retry-v1`.
- Sonic execution detail shows `桥接版本：2026.07.26-qwen3.7-result-retry-v1`.
- `midscene_model_name=qwen3.7-plus`.
- `midscene_model_family=qwen3`.
- `yaml_dry_run` and `apk_install` capabilities.
- device market name, Android version, resolution, and installed app version.

## Nginx

Optional static web + API reverse proxy:

```bash
sudo cp deploy/nginx-midscene-task.conf /etc/nginx/conf.d/midscene-task.conf
sudo nginx -t
sudo systemctl reload nginx
```

`deploy/install-server.sh` also writes a small upload-size override when Nginx is
available:

```bash
client_max_body_size 300m;
```

If the public page is served by the Sonic reports container, the installer writes
the same 300M limit into that container and reloads Nginx there. Override with
`NGINX_CLIENT_MAX_BODY_SIZE=300m` only when the server needs a different limit.

Then open:

```text
http://<server-ip>:8088/task-manager.html
```

Check both static web and API proxy:

```bash
curl -I http://<server-ip>:8088/task-manager.html
curl http://<server-ip>:8088/api/health
curl http://127.0.0.1:8088/ai-gateway/health
curl http://127.0.0.1:8088/ai-gateway/ai/providers
curl http://127.0.0.1:8088/ai-gateway/ai/model-router
curl -X POST http://127.0.0.1:8088/ai-gateway/ai/providers/test \
  -H "Content-Type: application/json" \
  -d '{"providerId":"qwen_plus"}'
```

The browser page must call AI through the same-origin `/ai-gateway/` reverse
proxy. Do not put `http://127.0.0.1:8090` or the HighwayAPI URL into
`task-manager.html`; browser `127.0.0.1` is the user's computer, not the server.

If port `8088` is served by the Sonic reports Docker container, sync the page
inside the container after deployment. `install-server.sh` does this
automatically when it detects `sonic-server-272-midscene-reports-1`.

Manual fallback:

```bash
CONTAINER=sonic-server-272-midscene-reports-1 bash deploy/sync-docker-web.sh
curl -s http://127.0.0.1:8088/task-manager.html | wc -c
```

## Upgrade

If the server keeps a git checkout at `/opt/midscene-task-platform-src`, use
the single update script after each `main` push:

```bash
cd /opt/midscene-task-platform-src && git checkout main && git pull --ff-only origin main && bash deploy/update-main-server.sh
```

The leading pull updates the deployment script itself. The script then confirms
`origin/main`, removes legacy systemd or PM2 launchers that still reference
`midscene-upload.py`, installs the runtime files, and restarts
`midscene-task`, `midscene-api-worker`, and `midscene-api-scheduler` when those
services exist. It verifies the exact release revision, the login contract, both
health endpoints, and `/api-test/` static assets. This is the only supported path
for routine deployments from the server Git checkout.

The update script also snapshots running containers whose names start with
`sonic-server-272-` before installation and verifies the same containers are
still running afterward. It never stops, starts, or recreates Sonic containers.
If a previously running Sonic container exits during deployment, the deployment
fails with the affected names and a recovery command instead of reporting a
false success. Override the observed prefix with `SONIC_CONTAINER_PREFIX` when
the Sonic Compose project uses another name.

To inspect and recover existing stopped Sonic containers without changing
volumes:

```bash
docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}' | grep -i sonic
docker ps -a --format '{{.Names}}' | grep '^sonic-server-272-' | xargs -r docker start
```

If the web page still says the backend is preparing, inspect the stopped or
unhealthy service with `docker inspect` and `docker logs`; an HTTP 200 from the
client web container only proves that the static frontend is running.

Do not append a separate `install-server.sh`, `systemctl restart`, or `curl` to
that command. Direct `install-server.sh` remains only for extracted release
packages that do not contain a Git checkout.

The installer preserves the existing `/opt/midscene.env` and AI Gateway
provider configuration. When upgrading the production model to Qwen3.7 Plus,
update both existing files before restarting:

```bash
sed -i "s/^export DASHSCOPE_MODEL=.*/export DASHSCOPE_MODEL='qwen3.7-plus'/" /opt/midscene.env
sed -i "s/^export DASHSCOPE_VL_MODEL=.*/export DASHSCOPE_VL_MODEL='qwen3.7-plus'/" /opt/midscene.env
if grep -q '^export MIDSCENE_MODEL_FAMILY=' /opt/midscene.env; then
  sed -i "s/^export MIDSCENE_MODEL_FAMILY=.*/export MIDSCENE_MODEL_FAMILY='qwen3'/" /opt/midscene.env
else
  printf "\\nexport MIDSCENE_MODEL_FAMILY='qwen3'\\n" >> /opt/midscene.env
fi
jq '.providers.qwen_plus.model = "qwen3.7-plus"' \
  /opt/ai-gateway/config/providers.json > /tmp/providers.json
install -m 0644 /tmp/providers.json /opt/ai-gateway/config/providers.json
pm2 restart ai-gateway --update-env
systemctl restart midscene-task
```

Copy the matching `windows-midscene-runner.py` to
`D:\sonic\midscene_run\windows-midscene-runner.py` and restart the NSSM service.
Verify `/api/health`, `/api/models`, and `/api/runners`; do not start a real
device job until all three report `qwen3.7-plus / qwen3`.

The install script updates Python service files, `ai_skills`, the app copy of
`task-manager.html`, and the Sonic reports Docker web copy when that container
exists. Prompt/schema-only changes are read at runtime, but the install script
is still the safest way to keep the server copy consistent.

## Cleanup Old Packages

For QA host maintenance, see [QA storage and scheduled retention](qa-storage/README.md).
The separate release hook keeps the latest three numeric installation packages
in its upload directory. Preview the matching files first.

```bash
DRY_RUN=1 KEEP=3 bash /opt/midscene-task-platform/deploy/cleanup-server-packages.sh /tmp
KEEP=3 bash /opt/midscene-task-platform/deploy/cleanup-server-packages.sh /tmp
```

The hook only considers top-level regular files owned by the caller with the
numeric names produced by `package-server.sh`, such as
`midscene-task-platform-20261112-040000.tar.gz`. It skips linked files,
custom version names, hidden files, extracted directories and nested files.
Do not schedule this count-based release hook as the QA retention service.

### Print cancellation recovery (2026-10-19)

Update the server with `bash deploy/update-main-server.sh`. The server alone does
not upgrade desktop Runners. After all jobs finish, back up and replace the
installed Mac `mac-midscene-runner.py`, then restart each existing Android/iOS
Runner with its configured launcher. Keep the existing environment and Runner ID;
do not start duplicate processes. Verify heartbeat capability `ui_print_recovery_v1`.
The adapter requires the verified Midscene 1.13.x integration. Windows does not
advertise this capability and rejects these cases before any application action.

The default cancellation budget is 180000 ms / 8 attempts / at least 10000 ms
after explicit temporary failure. Draft policy values may only reduce the total
time/attempt caps; retry delay is 10000–60000 ms. Submit is performed once, followed
by binding the new task and cancellation. Processing states never trigger repeated
taps. Task identity uncertainty, timeout, disconnect or interruption requires
manual physical-task inspection; stopping the UI test does not stop a printer.

Current visual binding requires a visible unique printer ID and task ID. A model
name, list position or the recording's old number is never an identity substitute.
Screens without those identifiers need a separately verified identity/status
source before this workflow can be accepted on physical hardware. Do not claim
real printing acceptance from simulated state-machine checks or generated YAML.

# API 显式思考模式专用 worker

`midscene-api-thinking-worker.service` 只消费 `api-testing-thinking-v1` 队列，与原
`midscene-api-worker` 并行运行；它不会发布普通 worker 的健康心跳，也不会恢复普通队列的监控。
部署时先确认网页、主服务、专用 worker 和 AI Gateway 均包含同一版本的 thinking-v1
协议，再依据本机的标准发布流程安装并启用该 unit；现有安装脚本不会自动启用它。
主服务和 Gateway 版本均须完成健康检查，不能只安装 worker 就声称端到端可用。
新服务使用独立 Celery 节点名；原 worker 继续仅订阅 `api-testing` 队列。

读取任务详情保持只读，未被消费的任务会保持排队状态，需要检查专用 worker 和队列；
worker 若收到超过 300 秒的任务会拒绝调用模型并标记为兼容 worker 超时。
broker 可能丢弃已过期消息，此时任务不会自动终结。
已开始的任务若被重新投递，将标记结果不确定并阻止重复调用。
若 broker 或 worker 永久故障导致没有重投，运行中任务仍可能停留在运行状态，需排障，
不得把该机制当作所有故障均自动恢复或严格只收费一次的保证。

### 手机埋点测试

测试平台按常规发布流程更新。在连接荣耀 Magic Vs3（A9TU024622000978）或 OPPO Reno9（ecbfd645）的 Mac 上，将
`mac-midscene-runner.py`、`mobile_tracking_runner.py`、`mobile_tracking_observer.py`
放到同一 Runner 目录。荣耀专用 Runner 使用独立 RUNNER_ID，设置 DEVICE_ID=A9TU024622000978。默认采集线上 `https://event.gongfudou.com/event/zxbEvent`。需要换环境时可设置 `TRACKING_EVENT_URL`。在原启动环境
设置 `TRACKING_MITMDUMP` 为 mitmdump 的绝对路径（在 PATH 中时可省略）。
可用独立 Python 环境安装 mitmproxy。HTTPS 采集需要测试构建已信任该测试代理；
未取得可解析请求的项目标为待实测。若手机 Wi-Fi 已指向本机 Proxyman，Runner 复用现有监听并按手机 IP、运行时间和配置的上报路径读取记录。其他既有代理标为待实测。
在现有 Runner 空闲时重启该进程。上传方案、选手机、点「开始测试」，工作台通过 AI Gateway 按需求行规划手机操作，自动执行能定位的导航步骤并导出 Excel。采集接收该上报路径上的各请求类型。实际事件与源表逐行匹配，请求分组以本轮抓到的数据为准。运行时保持工作台页面打开。报告按所选手机和最后一步操作的时间窗核对事件时间、请求发送时间、实际字段、HTTP 状态及业务回执。接口图由脱敏请求数据生成。Excel 可按原始行看结论，Word 可回填原文；保存的实测表可在「查看以往实测表」按账号查看。


### iPhone 埋点 Runner

在与指定 iPhone 通过 USB 配对的 Mac 上，更新同一发布版本的 `mac-midscene-runner.py`、
`mobile_tracking_ios.py`、`mobile_tracking_runner.py` 和 `mobile_tracking_observer.py`。
使用已配置的 iOS Runner，确认 `MIDSCENE_RUNNER_PLATFORM=ios`、`IOS_DEVICE_ID` 为所选 iPhone 的 UDID，
`IOS_EXECUTION_ENABLED=1`，智小白 3D 的映射为 `com.kfb.model` → `com.kfb.3d`。保持手机解锁。
设备列表按这部手机 WDA 的状态及 Wi-Fi 地址核对本机 Proxyman 的目标地址回执，最多缓存 30 秒。
目标手机已就绪、Wi-Fi 地址已核对且 Proxyman 可读取时，即可从网页开始首次采集。设备列表在收到首笔回执前显示「可开始，尚待核对本机首笔回执」。
启动任务后 Runner 在所选设备的目标应用中定位可见控件，只将实际操作时间窗内的请求计入结果。

安卓动态首页的分类文字使用 UIAutomator2 读取。请在运行 Mac Runner 的同一 Python 环境执行 `python3 -m pip install uiautomator2==3.5.2`。
部署后可直接打开 `/task-manager.html?view=tracking`，或点左侧主导航「埋点测试」。

「新建测试 → 选择 iPhone 13 → 验证 iOS 抓包连接」可独立检查代理。诊断由所选手机访问两次随机测试地址再切回智小白，只展示归属核验和上报、业务回执的计数。更新 Mac Runner 时一并复制 `mobile_tracking_ios_probe.py`，所用 Mac 需要已配对 iPhone、Xcode 的 devicectl 和 Proxyman CLI。业务动作仍由正常 iOS 自动操作流程运行。
