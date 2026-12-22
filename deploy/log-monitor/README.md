# 工作台服务日志巡检

在测试平台服务器上，每五分钟读一个已结束的五分钟窗口。来源为本机 systemd journal 中的 midscene-task、midscene-api-worker、midscene-api-thinking-worker 和 midscene-api-scheduler 四个常驻监测来源。另按实际部署情况采集需求设计与发包验收、视觉巡检及网页验收。统计 HTTP 5xx、Python traceback、journal 严重级别 0 至 3 或含 ERROR、CRITICAL、FATAL 标记的日志行。每行只记一类，同一异常可能产生多行。HTTP 5xx 仅统计 journal 中实际存在的 HTTP 访问日志行。工作台 TaskHTTPHandler 默认关闭逐请求访问日志，因此这里的计数不能作为完整的接口 5xx 统计。状态和通知仅含固定类别、计数、服务名、时间窗及只读复查命令。

## 只读预演

从部署目录运行。可重复指定白名单中的 `--unit`，省略时检查四个固定来源和已启用的可选来源。预演只读日志和已接入的网页验收队列汇总并输出 JSON，无需飞书配置，也不创建状态文件。

```sh
python3 deploy/log-monitor/monitor.py --dry-run --unit midscene-task.service
```

`coverage=complete` 表示可以读取该服务的 journal，且该窗口的日志读取完整。日志源不存在、没有历史可见记录、命令缺失或权限不足时返回 `source_unavailable`。每个服务每窗最多分析最新 500 行，超限或字段无法解析时标为 `partial`。非完整窗口的退出码是 2，只有完整观察到零命中才会结束该源的错误告警。恢复消息仅描述这一窗口的日志观测。

## 需求设计与发包验收

巡检器仅检查 `/etc/midscene-feishu-project/mobile-acceptance.json` 文件是否存在，并用 `systemctl is-active --quiet midscene-mobile-acceptance.timer` 确认定时器在运行。它不读取配置正文，也不启动服务。实际采集的是 `midscene-mobile-acceptance.service`，该服务每次执行结束后正常退出。未部署或停止定时器的主机跳过该来源，下一次自动巡检移除需求任务当前状态，保留历史窗口。定时器查询超时或结果不明时保留上一次状态，超过 360 秒便显示过期。单独指定 `--unit` 不改变其他服务的状态。

需求任务额外识别冒烟节点写回、发包验收、缺陷复测和发版规则的异常标记。正常等待安装、等待设备或冒烟未通过不作为服务异常。没有写入 journal 的工作台状态仍需到原任务核对。历史调查只将实际采集过的需求任务窗口计入应核对的窗口总数，未完整采集的窗口不作为证据。时间重叠不能证明异常由某次执行引起。

## 视觉巡检和网页验收

只有按仓库标准路径安装了可选服务且服务或对应定时器已运行时才自动加入。与需求任务相同，确认停用后移除当前状态，不删除历史。不会启动或停止服务，也不发起验收。未部署这些服务时保持原来的四个固定来源。若使用其他单元文件目录或配置路径，需按部署位置调整监控程序中的对应路径。

- 视觉巡检检查 /etc/systemd/system/midscene-visual-regression.timer 与定时器活动状态，采集 midscene-visual-regression.service 的单轮汇总。每次约 10 分钟，容许执行和调度延迟。正常五分钟窗口没有回执不会清除告警。从开始观察或最近一轮回执起，连续 20 分钟没有新回执且当前可以完整读取日志时提示缺少回执。真机任务正在执行导致的 deferred 表示延后，不计作错误或队列积压。partial 或非零错误数提示检查不完整。
- 网页验收检查 /etc/midscene/web-acceptance.json 是否存在以及 midscene-web-acceptance.service 是否活动。通过与工作进程相同的运行环境定位 web-acceptance.sqlite3，以只读连接在采集时获取队列汇总和心跳。队列数包含正常排队，只有等待超过 30 分钟或执行租约已到期才提示积压或超时。90 秒内无有效心跳提示缺少近期心跳。无法读取时显示未知，绝不按零条处理。不会读取任务正文、用户或截图，不会领取或修改任务。
- 服务日志巡检页用北京时间显示采集窗口结束时间、上次完整采集和最近一次恢复。视觉、网页的上次正常回执按采集窗口标记，代表收到完整巡检汇总或有效心跳且该窗无异常，不能替代用例结论。日志可读性恢复单独提示，这两个来源还须取得新的正常回执才更新最近恢复时间。历史调查仍只统计完整的日志窗口，网页实时队列快照不推算为历史积压。其他服务没有同等队列证据时不显示队列数量。

## 持续运行

将仓库中的服务和定时器安装到已有工作台主机。部署账户需能读取已启用来源的 journal，服务使用专属的 0700 状态目录。以下命令启用日志采集并写入本机状态。

```sh
sudo install -m 0644 deploy/log-monitor/midscene-log-monitor.service deploy/log-monitor/midscene-log-monitor.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now midscene-log-monitor.timer
systemctl list-timers midscene-log-monitor.timer
sudo journalctl -u midscene-log-monitor.service -n 3 --no-pager
```

飞书投递默认为关闭。需要通知时，在 `/etc/midscene-log-monitor.env` 配置 `MIDSCENE_LOG_MONITOR_NOTIFY=1`。投递复用工作台 `/opt/midscene.env` 已配置的 `FEISHU_WEBHOOK_DEFAULT`。下一次巡检即读取配置，外部投递会发生在发现错误、采集缺失、监控中断或恢复时。不要在命令行粘贴机器人地址。

状态位于 `/var/lib/midscene-log-monitor/state.json`，工作台 Web 服务与定时器共用 midscene 系统账号。具有平台配置权限及平台共用数据范围的登录用户可通过工作台或 `GET /api/platform/log-monitor/status` 查看白名单服务的错误类别、条数、覆盖和投递状态。接口只读取现有状态。首次定时采集前显示 unavailable，所有来源的窗口结束时间都在 360 秒内显示 current，超过该时间或有来源仍未采集显示 stale。新鲜度与来源本身是否可读分别展示。状态文件中每个服务保留最近窗口和最近一次告警。同目录的 history.sqlite3 按服务与窗口去重，仅保存最近 48 小时的采集覆盖、时间和三种固定错误计数。失败调查按本次 API 或 UI 的实际起止时间读重叠窗口，优先有错误的窗口，最多展示 8 个，并标明完整覆盖数量。未运行巡检期间无法补回历史窗口。持续异常只发送一次，同一窗口重跑会沿用已存状态。明确拒绝或渠道缺失会在后续窗口重试最近状态，更新的状态变更取代旧通知。接收端业务码 0 记录为 `sent`；无有效回执、网络超时或发送期间进程退出记录为 `unknown`，需人工核对群内记录。恢复后跨过的窗口以 `gap_seconds` 记录；计数只覆盖实际观测窗口。

## 智小白业务日志接入范围

上述来源只覆盖工作台服务器。智小白 App 后台、其他主机、容器或测试数据库尚未在该巡检器接入。接入前需要服务负责人提供实际 QA 环境标识、业务服务名、日志平台与只读数据范围，以及代表性的错误和正常样例，再把对应只读来源和识别规则加入白名单。跨环境同名服务应使用不同的来源标识与告警渠道。平台原有按执行和用例绑定的设备日志继续用于单次失败取证。
