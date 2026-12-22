# QA 服务器空间巡检和清理

这组文件只为 QA 主机上的 systemd 服务准备。工作台代码、设备、数据库和容器都不随包更新。已有的 `midscene-ui-report-retention.timer` 每天 03:30 独立运行，继续负责保留 30 天的 UI 报告。

## 每天 04:20 做什么

- 北京时间 04:20 读取可用空间、可用内存、交换分区、测试服务内存限额和内存不足导致的强制终止次数。统计执行库、操作库、恢复备份、调度备份、通知日志及容器当前日志的大小。错过的任务可在机器恢复时补查。
- 只扫 `/`、`/root`、`/tmp`、`/var/tmp`、`/data` 的直属文件和根目录符合指定名字的 QA 上传目录下一层。只考虑明确匹配发布名称的 .tgz 和 .tar.gz。修改时间和文件状态变更时间都超过 30 天才进入候选。
- 只识别由 root 持有、无共享写权限、无其他硬链接的普通文件。流水读取包内目录和 gzip 校验，要求有清单、发布脚本、代码文件。数据库、回归证据、嵌套压缩包、资料、非预期类型和无法验证的归档会保留。不会将包解压到业务目录，不执行包内脚本，不删除目录。
- 复查进程占用、文件身份及任务状态后才删除。每次最多检查 120 个包、合计最多 512 MiB，下次从上一次检查位置继续。单个包展开超过 128 MiB 或成员超过 8192 个会保留。已删的旧包不能通过停用定时器恢复。
- 只为 `/opt/midscene-learning/sonic-notify.log` 启用专用轮转。服务按写入重新打开文件，轮转时改名并创建新文件，不拷贝截断。每天检查一次，超过 64 MiB 可在检查时提前轮转。新轮转的文件延迟一次再压缩。过期文件只在轮转时按 30 天检查，空日志期间可能继续保留。64 MiB 不是全天实时上限。
- 不处理 SQLite 数据、恢复副本、用户视频、生成任务、APK、用例、原始报告、Docker 日志和系统日志。不要把原有按数量清理发布包的脚本加入此定时器。

## 资源与保护条件

共用 QA 维护锁。应用不可用、数据库只读探测失败、存在未结算 UI 批次、设备占用或 Monkey 在排队或执行时，跳过变更。每个包删除前复核，轮转前再次核对。任务状态读取失败时按繁忙处理。

若主机可用内存不足 20% 或低于 1 GiB、测试服务已用内存达到限额的 85%、可用磁盘不足 512 MiB，也跳过变更。清理进程使用低优先级磁盘读写和最多四分之一核 CPU，内存软限制 96 MiB、硬限制 160 MiB，超时 6 分钟。这些限额只约束清理进程。

预警写入本机 journal 和最后一次状态。磁盘使用率达到 80% 或可用少于 20 GiB、内存紧张、服务新增内存不足终止、容器活动日志超过 5 GiB，或两次有效采样相隔一小时以上且单个受测数据库或通知日志折算增长超过 1 GiB/天时提示。没有发送飞书消息。

## 安装与验收

通过已授权的 QA 堡垒机核对主机与发布包 SHA-256，在新的私有目录解开经过校验的五文件包。以下命令在解压目录内用 root 执行。先只检查配置。

```bash
bash install.sh check
```

检查用 systemd 验证单元和时区，用 logrotate 调试模式验证规则，并用 midscene 身份只读核对任务。已存在的不同版本会阻止覆盖。看到 `UI_BUSY_OR_UNVERIFIED` 时核对任务和错误信息。只有收到本次启用和删除范围的确认，才执行安装。

```bash
bash install.sh enable
systemctl is-enabled midscene-storage.timer
systemctl is-active midscene-storage.timer
systemctl list-timers --all --no-pager midscene-storage.timer
python3 -IB /usr/local/lib/midscene-storage/storage_guard.py preview
```

安装先执行一次只读预览，启用定时器时允许补跑错过的时段。预览的 `packages.eligible` 是按名称和时间初筛的数量，`cleanup.preview_paths` 才是通过内容与占用检查的路径。预览仍会列出候选，即使 `skip` 表示当前禁止变更。

在空闲窗口且试跑已获准后执行一次并核对。已启用的定时器不需要每天手动执行。

```bash
systemctl start midscene-storage.service
systemctl show midscene-storage.service -p Result -p ExecMainStatus
journalctl -u midscene-storage.service -n 30 --no-pager
python3 -m json.tool /var/lib/midscene-storage/last.json
df -h /
free -h
curl -fsS http://127.0.0.1:8088/api/health | python3 -c 'import json,sys; print(json.load(sys.stdin).get("ok"))'
```

检查本次时间、`skip`、`cleanup.interrupted`、`cleanup.removed`、`cleanup.removed_bytes`、`notify_rotation` 和 `warnings`。锁被占用只会留下 journal 记录。服务返回 0 也可能是跳过。轮转的 `checked` 表示已运行检查，需另核对日志新旧文件。磁盘可用空间同时受业务写入影响。

停用后续计划时不打断正在运行的清理。

```bash
systemctl disable --now midscene-storage.timer
systemctl is-enabled midscene-storage.timer
```

## Docker 日志单独处理

`compose.log-limits.yaml` 为后续维护提供配置，未放进定时安装包。两个服务分别保留最多 5 份、每份 100m。现有工作台页面在报告容器的可写层中。只挂载了 tasks 和 reports 等子目录。未验证网页副本前不能重建现有容器。

1. 在空闲维护窗口保存完整静态目录、Web 配置、已用镜像和现有 Compose 配置，排除已有独立挂载的任务和报告数据。对源文件和持久化副本逐一比对摘要，先在隔离实例验证入口、静态资源、报告链接及回滚。
2. 确认 `VERIFIED_QA_WEB_ROOT` 指向已验证目录后，仅用原 Compose 配置叠加模板检查合并结果。未设置时模板拒绝解析。保留原有子目录挂载、网络、镜像与环境。模板本身无法替代文件校验。
3. 另行安排重建窗口。重建后再验收健康、入口摘要、报告和容器日志选项。不要清空正在被 Docker 写入的日志。详情见 [Docker 日志轮转设置](https://docs.docker.com/engine/logging/drivers/json-file/) 和 [配置的生效范围](https://docs.docker.com/engine/logging/configure/)。

## 仓库中复测

```bash
python3 -B -m pytest -q tests/test_qa_storage.py tests/load_agent/test_deploy_scripts.py
python3 tests/backend_static_checks.py
bash -n deploy/qa-storage/install.sh
bash -n deploy/cleanup-server-packages.sh
git diff --check
```
