# 飞书项目需求接入

同步任务每五分钟读取指定空间已提测的工作项。插件需要该空间的工作项读权限，平台服务账号需要目标应用的 `ui.view` 和 `ui.execute`。同步按工作项类型和空间再次核对每一条返回记录。飞书未返回可读验收条件时，该条保留为同步错误。工作台首页展示已接入需求。批次提交、Runner 执行和缺陷创建分别显示各自结果。[飞书项目工作项筛选接口](https://project.feishu.cn/b/helpcenter/1p8d7djs/19pti4e2)

在服务端现有凭据管理中配置 `FEISHU_PROJECT_PLUGIN_ID`、`FEISHU_PROJECT_PLUGIN_SECRET` 和 `FEISHU_PROJECT_USER_KEY`。在 `/etc/midscene-feishu-requirements.env` 设置 `MIDSCENE_FEISHU_REQUIREMENT_CONFIG` 和 `MIDSCENE_REQUIREMENT_BINDINGS` 为两个服务端 JSON 文件的绝对路径。工作台进程需读取同一个 `MIDSCENE_REQUIREMENT_BINDINGS` 和同一套身份、批次数据库、任务目录及 `UI_SIMPLE_FLOW_ENABLED=1` 环境。用实际部署值替换以下示例。

源配置中的 `project_key` 使用飞书项目空间 ID。`search_group` 使用该空间标记「进入测试」的条件。`acceptance_field` 支持文本或字符串列表。只有租户启用且字段确实存在时才填写可选的 `scenario_field`、`revision_field`。省略 `revision_field` 时使用标题、验收条件和业务场景内容的摘要作为版本，重复轮询和无关字段变更共用同一批次。

```json
{
  "project_key": "example_project",
  "work_item_type_key": "story",
  "app_id": "com.kfb.model",
  "username": "qa-service",
  "user_id": "platform-account-id",
  "acceptance_field": "field_acceptance",
  "scenario_field": "field_scenario",
  "search_group": {
    "conjunction": "AND",
    "search_params": [{"param_key": "work_item_id", "operator": "HAS ANY OF", "value": [123456]}],
    "search_groups": []
  }
}
```

示例条件适合用一个已授权工作项试运行。正式启用时换成实际提测筛选条件。工作台管理的映射可以按场景复用，也可以把 `scenario` 替换为 `requirement_id` 和 `revision` 绑定单个版本。后者优先。通过首页手工录入的需求使用来源 `workbench` 及精确的需求版本映射。缺少映射的需求可在工作台查看，补齐后重新接收同一条需求即可继续。有现有需求设计权限的账号可将原需求标题、版本和验收条件保存为本人的设计材料，在「需求生成测试设计」中继续。保存材料不启动模型或 Runner。

```json
[
  {
    "source": "feishu-project:example_project",
    "app_id": "com.kfb.model",
    "scenario": "navigation",
    "runs": [{
      "execution_policy": "reviewed_non_printing",
      "cases": [{"case_id": "published-case-id", "revision": "sha256-of-reviewed-published-yaml"}],
      "target": {"platform":"ios","runner_id":"registered-runner-id","device_id":"registered-phone-id"}
    }]
  }
]
```

由维护者逐条审阅已发布用例的固定内容，确认不会下发真实打印任务后填写其 SHA-256。每个平台最多三条冒烟。Android 和 iOS 分别填写已验证的版本与手机。同步仅下发映射中列出的这些用例。设备忙、Runner 不支持或修订变化会记录阻断原因。已绑定的请求保存原版本和设备。新的基线快照使用新的需求版本。测试状态可在工作台对应批次查看。

按实际运行目录安装随附的 service 和 timer。配置部署本身不代表接入已验证。

```sh
sudo install -m 0644 deploy/requirement-intake/midscene-feishu-requirements.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start midscene-feishu-requirements.service
sudo journalctl -u midscene-feishu-requirements.service -n 20 --no-pager
sudo systemctl enable --now midscene-feishu-requirements.timer
```

单次启动会按上述范围入库并下发通过预检的冒烟。先用已授权的一个需求核对需求编号、原条款、手机、Runner 报告和飞书项目缺陷，再扩展筛选范围。服务日志只写状态数量及无法接入的工作项编号、原因码。

## 服务器填写入口

工作台服务与需求同步服务可以共用 root 所有、权限 0600 的 `/etc/midscene-feishu-requirements.env`。样例见 [环境文件](feishu-project.env.example)。使用服务管理器的 `EnvironmentFile` 指向此文件，保留工作台原有环境及批次存储配置。实际配置文件需允许服务用户读取。更新凭据后在空闲窗口重启工作台，先对指定的一条需求运行同步服务并核对结果，再启用定时器。

## 按真实节点试运行

空间 `67a45d4c1b9ba3fa23a3ca0a` 的需求类型为 `story`。试运行在开发和转测两项源配置中共用下列范围，把开发和转测的节点 ID 分别放入各自的 `current_node_ids`。两阶段可配置完全相同的 `"title_contains":"【APP】"`，只接入详情标题含该文字标签的需求。搜索命中但详情标题不符时记录 `outside_title_scope`，跳过读取 PRD、生成与派发；已更名出范围的需求会撤销旧的打包上下文。配置后同步按搜索结果批量读取工作项详情，用 `current_nodes[].id` 核对该条需求在本次同步时的节点。开发和转测使用同一搜索条件时，两组节点必须齐全且没有交集。如果工作项同时命中两阶段，平台记录节点冲突并等待下一次同步。

```json
{
  "project_key": "67a45d4c1b9ba3fa23a3ca0a",
  "work_item_type_key": "story",
  "search_group": {
    "conjunction": "AND",
    "search_params": [{"param_key": "work_item_id", "operator": "HAS ANY OF", "value": [7082224050]}],
    "search_groups": []
  }
}
```

上述空间中，Android 开发、iOS 开发、Server 开发的节点 ID 依次为 `waiting_for_android_development`、`state_75`、`waiting_for_ios_development`，公共测试冒烟和 QA 验证为 `state_65` 和 `state_51`。首次试运行时，按业务确认的共同转测节点配置。需求 7082224050 在 2026-11-28 回读为生产验收 `state_62`，在上述两组节点之外，对应单次日志为两个 `outside_current_node`。实际工作项 ID 命中、节点外跳过及设计完成在日志中分别核对。手机版 Figma 链接字段是 `field_4`，文件范围为 `2jTQVOVDORiU3yQlQQBsoJ`。需求文档字段是 `wiki`。专用 QA 包、服务账户与手机 Runner 使用部署时已核实的登记值。尚无可核实的专用 QA 包时，转测项可设置 `"build_source":"packaging_hook","qa_packages":{},"generated_targets":{}`。开发照常同步，命中转测节点时工作台显示等待专用 QA 包，CI 发来的构建被拒绝。

飞书设计字段指向整张 Figma 画布时，可在精确需求的配置中增加 `figma_canvas_frame`。原字段仍提供文件和画布。每轮通过 Figma 文件接口读取指定图层及其祖先，核对文件、画布、画板、图层 ID、图层名和可见性，再按本次文件版本导出画板。图层移到其他画板、隐藏或改名时，工作台暂缓生成并撤销该需求旧的打包上下文。相同正文与画板图复用已有的设计及模型回执。

例如「APP+Pad 全局加载优化」7169491764 的历史验收文字取自 `description`。启用新版用例生成时需关联正式需求文档，并用 `prd_field` 指向该字段。手机画布来自 `field_1e9d17`。在独立的 `development_design` 配置中，使用该工作项 ID 的等值范围和实测开发节点，设置 `figma_files` 为单个手机文件，再加入下列绑定。可为现有五分钟轮询的 oneshot 服务追加 `ExecStart=/usr/bin/env MIDSCENE_FEISHU_REQUIREMENT_CONFIG=/etc/midscene-feishu-project/global-loading.json /opt/midscene-task-platform/.venv/bin/python -m task_server.services.feishu_requirement_sync`，沿用服务身份和环境。

```json
{"figma_canvas_frame":{"file_key":"2jTQVOVDORiU3yQlQQBsoJ","canvas_id":"9232:7925","frame_id":"10051:21131","layer_id":"10108:21997","layer_name":"全局加载"}}
```


开发负责人使用飞书角色字段时，缺陷配置的 `developer_assignment` 可填 `{"requirement_type":"story","developer_field":"role_owners","developer_role":"Server","assignee_field":"<缺陷模板的可写单人字段>"}`。按实际责任角色填写 `developer_role`，仅当该角色唯一且含一名成员时指派。目标字段为多人字段时，在 developer_assignment 中增加 `"assignee_field_type":"multi_user"`，写入单一负责人的数组。本空间实测缺陷处理人为 `issue_operator`，应用级 `"requirement_link_field":"_field_linked_story"` 则写入同一空间、本次需求的数值 ID。普通单人开发字段继续沿用三项配置。角色值和角色负责人结构见[官方 SDK](https://github.com/larksuite/project-oapi-sdk-golang/blob/f35d9ad3ad7b362722a54b16ea2697bf733ae8ee/model/field_value.go)。

开发与转测同步使用已激活且完成初次改密的平台身份，需为超级管理员，或具有 `platform.configure`、`ui.view` 及全部 UI 应用范围。转测还需目标应用的 `ui.execute`；飞书缺陷登记另需 `platform.notify`。

## 开发出用例，转测后按 QA 包开测

生命周期接入使用同一个同步服务。将源配置写成两项数组，分别设置 mode 为 development_design 和 qa_build_smoke；两项共用工作空间、需求类型、服务用户、应用、验收字段、版本字段及 Figma 配置，search_group 可分别选择本空间真正的开发节点和提测节点，也可按工作项范围搜索，再用各自的 current_node_ids 限定实际开发与转测节点。原来的单对象配置沿用既有提测冒烟行为。联调先把两个筛选条件都限定到同一条测试需求。

- 开发节点先读取飞书需求文档正文。默认使用已映射的验收文档字段；原验收字段是 `description` 时，设置独立的 `prd_field` 或沿用飞书默认的 `wiki` 字段。正文读通后，工作台按飞书设计字段、PRD 内的 Figma 链接、`figma_files` 授权文件的顺序查找关联画板。搜索文件沿用现有 `FIGMA_TOKEN` 或 `FIGMA_ACCESS_TOKEN`。找到可用画板就结合正文生成，未找到可用画板时可在测试指令任务中确认「先按需求文档生成」。确认只适用于当前需求、规划版本及正文。PRD 版同步到 AgileTC 并保留视觉待验证状态，补齐设计稿后任务继续。需求设计库沿用当前单账号 32 份材料额度。
- 首页需求进度可以展开生成的用例。既有设计、历史已跑批次和原始截图均按当时版本保留。同一份 PRD 和同一组设计图重复送达复用结果。转测后再改设计也会生成新稿，先前包对应的材料失配时暂停开测。模型失败先保留原因；同份材料最多自动补试两次（至少间隔五分钟和三十分钟），历史结果保留。
- 转测配置 qa_packages，按 android 或 ios 填写**专用 QA 包或 bundle ID**。设备必须已装对应包。可切生产地址且不能证明实际环境的通用包，暂不接这套自动投放。build_source 为 packaging_hook 时由 CI 同时发飞书卡片和机器回执；为 project_field 时由打包服务独占写入 build_field。普通群成员的消息和截图无法作为构建凭证。
- 对应设计已有人验证过的可执行基线，在既有绑定中将 revision 填为设计材料 source_id。每端的 cases 最多三条，remaining_cases 可选。第一次规划后冻结冒烟、后续用例、设备和各自发布版本；冒烟结束后，在后续同步周期检查首次执行是否全部有明确终态且至少一半通过，满足才继续。每个阶段独立幂等。新增功能仅生成设计、没有已验证脚本时，首页显示待绑定已发布基线。当前自动调度复用 UI Runner，接口和人工项会展示在设计中。
- 缺陷配置可带 developer_assignment，例如 {"requirement_type":"story","developer_field":"field_developer","assignee_field":"field_assignee"}。后一个字段需为可写的单人字段。带 QA 构建的批次必须配置该路由。建单前读取同空间同需求的负责人 user key；空值、多人或无权限时保留调查结果，等待飞书项目补齐再重试。模板启用 required_mode=1 校验。证据规则沿用同一失败步骤及同版本断言。图片上传及原单跨环境复测另见 feishu-defects.md。

### 回调与打包接口

在服务器工作目录部署服务文件，监听端默认仅为 127.0.0.1:18746。外部入口由现有 HTTPS 反向代理仅转发下列路径，保留请求体大小限制。为 systemd 配置独立的 MIDSCENE_FEISHU_HOOK_TOKEN、MIDSCENE_FIGMA_HOOK_PASSCODE 和 MIDSCENE_QA_PACKAGING_TOKEN。环境文件与数据库目录必须与工作台指向同一数据源。在测试空间试通后启用 midscene-requirement-hook.service、midscene-requirement-events.path 与原有 timer。

| 回调路径 | 谁调用 | 结果 |
| --- | --- | --- |
| /hooks/qa/feishu-project | 飞书项目自动化操作，配置节点和字段变更规则及验签 token | 核对空间和 token，唤醒同步器重新读取需求 |
| /hooks/qa/figma | 授权文件的 Figma Webhook | 核对 passcode 和文件范围，合并唤醒；五分钟轮询可补漏 |
| /hooks/qa/build-context | CI 在开始打包时 POST token、project_key、requirement_id | 返回 data 中的 project_key、requirement_id、revision、source_id，把这份材料版本随构建保存 |
| /hooks/qa/build | CI 成功打出 QA 包、发送飞书通知时 POST token 和 build 对象 | 保存同份构建回执，转测先到或打包先到均可；每端取该需求版本下最高的构建序号 |

build 对象在 build-context 返回的四个字段外，需要 platform、environment（qa）、package、version_name、version_code 和 build_id，均为字符串。打包回调额外传正整数 build_sequence，取 CI 对同一端单调递增的构建编号。包名、版本名、版本号须与 Runner 实际安装记录相符。build_id 标识打包流水线；此路径能核对安装元数据，未获取可执行文件摘要。project_field 模式填同一结构化对象，省略 build_sequence。源码去重、构建回执去重、冒烟批次去重和缺陷回执分开保存。

联调需对照一条含高保真和开发负责人的真实需求、对应打包通知、设备安装版本和一次故意失败的 QA 断言。实际检查开发节点生成且不启动设备，PRD 或绑定帧变动引发新设计，无关帧保持原设计，转测与包到齐才启动，冒烟失败拦截后续，原单可在飞书测试空间由目标开发打开。群里既有旧卡片的字段适配和直接订阅群消息要根据打包机器人身份及样例另行验证。Figma FILE_UPDATE 有上游合并延迟。[飞书项目自动化操作](https://www.feishu.cn/content/ef835n76) [Figma 事件](https://developers.figma.com/docs/rest-api/webhooks-events/)

已验证场景也可跨需求版本复用。绑定配置保留 source、app_id、runs，将 requirement_id 和 revision 两项同时省略，改填 coverage。它包含 title、按需求顺序的 clauses（原验收文字）和 frames（每帧的 file_key、node_id、已入库 PNG 的 sha256，无图时为空数组）。平台优先使用精确材料绑定；没有时才查找验收内容完全相同且唯一的规则。设计图或业务断言发生变化后，旧的覆盖规则会停止匹配。

### 新需求的脚本与 QA 冒烟

开发阶段生成用例时，模型同时读取本版需求条款和绑定的 Figma 图稿，为有明确可见入口的移动 UI 用例给出分端导航步骤。工作台在需求的「查看测试用例」里展示每端脚本、可执行性评分或阻塞原因。生成的脚本属于该需求版本。人工用例、服务端断言和会实际打印等副作用步骤单独保留在设计里。

在转测配置的 `generated_targets` 中按应用和端指定 QA Runner 和设备，例如 `{"android":{"runner_id":"<已登记的安卓Runner>","device_id":"<QA手机编号>"}}`。同一项目的后续需求可以复用此配置。构建通知仍须匹配项目、需求、材料版本、QA 包名和机上版本。已有精确匹配的基线优先使用，其他需求读取本次生成并通过静态校验、评分和脚本 dry-run 的版本。首条先冒烟，有通过回执后再派发剩余脚本；设备忙、版本不符或执行未结束会显示在需求收件箱。重复通知复用原批次。

工作台手工登记的需求也可验收已安装的 QA 包。管理员在身份库目录的 `requirement-qa-targets.json` 按应用包名、平台登记专用 QA 测试机，格式为 `{"com.example.app":{"android":{"runner_id":"…","device_id":"…"}}}`。在需求设计详情展开「用已安装的 QA 包验证脚本」，输入机上版本，并保留页面直至冒烟返回。报告标识 `installed-版本号` 表示已安装包核对。打包系统推送的自动回归继续使用原始 CI 构建编号和服务端定时同步。

### 对照 Figma 与真机截图

在「测试工作台 → 需求回归与巡检 → 设计稿与真机对照」选择需求。已绑定设计稿的需求会带出 Figma 链接，也可粘贴飞书需求中「查看设计稿」的目标链接。点击「读取 Figma 画板」，选择画板、本人已有执行报告、对应步骤和手机实际使用的环境，点击「对照两张图并保存分析」。环境由操作人标注。

报告保留当次 Figma 版本、画板、真机步骤截图、原执行报告和视觉模型回执，可以从同一账号重新打开。平板画板和竖屏手机的排版需用相应设备复验。后台复用服务端 Figma 读取凭证和现有视觉模型配置。飞书项目空间授权由租户管理员管理。

### 知识库中的需求正文

当验收字段保存飞书知识库或新版云文档链接时，轮询器从配置的企业域名解析文档，通过飞书开放平台读取当前正文，再按实际内容计算版本。配置 `MIDSCENE_FEISHU_DOCS_HOST`、`FEISHU_DOCS_APP_ID` 和 `FEISHU_DOCS_APP_SECRET`。将目标知识库或单篇文档的阅读权限授予该应用，并开通节点与文档只读权限。文本超过平台设计容量会给出明确错误。拼图需求在工作项的 `wiki` 字段提供知识库链接，`field_4` 对应手机设计。后台定时读取与员工浏览器登录各自鉴权。[飞书知识库授权](https://open.feishu.cn/document/server-docs/docs/wiki-v2/wiki-overview)

个人账号可授权需求同步器读取指定 PRD。服务器使用官方飞书 CLI 的用户身份，凭据保存在服务用户专用的 `/var/lib/midscene-feishu-docs`（权限 0700）。安装时核对官方发布包校验和，将可执行文件放入 `/opt/midscene-feishu-docs/lark-cli`。使用与轮询器相同的系统用户及该专用 HOME，通过官方页面完成配置和个人只读授权。运行 `auth status --json --verify` 检查用户授权，并通过工作项里的真实链接读取节点和正文验收。持续同步需要可续期的用户授权。

在轮询器环境中设置 `MIDSCENE_FEISHU_DOCS_IDENTITY=user`，并将授权读取的文档标识以空格分隔配置在 `MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS`，例如 `wiki/<节点标识>`。链接须同时匹配原有企业域名。撤销个人授权后同步器会记录读取错误。请勿将个人密码、浏览器 Cookie 或用户令牌填入项目配置。

### Android 打包群与蒲公英网页安装

在设备所在的 Mac 上运行 `python3 scripts/feishu_android_build.py PROFILE --mode upgrade`。默认 lookup 只查询。new 要求设备未安装应用，upgrade 保留数据，reinstall 要求设备已安装、Android SDK 的 aapt 和 apksigner 可用，并显式传 --confirm-clear-data。脚本仅处理 Android 单 APK。Mac 需要可用的 Chrome、Node.js、Playwright 和原有 Python Runner 运行环境。

PROFILE 为管理员在 Runner 本机保存的 JSON，包含 environment（qa 或 production）、title（通知标题）、chat_id、sender_id、version、package、device、smoke_yaml（当前环境已验证的脚本）、runner_script 和 reports_dir。可用 runner_env_file 加载 Runner 配置，node_modules 指定 Playwright 的模块目录。飞书凭据由服务环境 FEISHU_BUILD_APP_ID 和 FEISHU_BUILD_APP_SECRET 提供。脚本只查询该群及指定发送者；QA 包通知须明确标记 QA 或测试环境。群通知和详情页的构建、版本须一致，网页直接下载无需蒲公英 API Key。正式版手动联调可传 --page、--build 和 --code。

服务器凭证任务使用本目录的 midscene-zxb-environment-renew.service 和 .timer。在已部署 scripts/renew_zxb_environment.py 及对应 EnvironmentService 条件更新后，通过 systemctl enable --now midscene-zxb-environment-renew.timer 启用。service 使用原有服务器授权配置。令牌无效时终止该环境更新，可从日志核对环境和业务码。

### 手机版打包群

智小白 3D 手机版分发规则：Android 直接下载 APK；iOS 在蒲公英手机版分发页输入安装密码后核对版本和 Build。iOS 执行机上的分发密码保存在运行用户的 `~/Library/Application Support/Midscene/package-download/ios-com.kfb.3d`（文件 0600），仅供该应用取包。

`midscene-mobile-builds.timer` 每分钟调用工作台现有应用身份读取两个已配置的群。Android 读取交互卡片的下载按钮，iOS 读取手机版文本通知。接收记录和检查点位于服务账号私有的 `/var/lib/midscene-mobile-builds/notices.sqlite3`。查询日志可用 `journalctl -u midscene-mobile-builds.service`。重复读到同一消息会保留原状态。未知机器人或 HD 包会跳过，已识别通知缺少必需字段会记录到 mobile_build_rejections。安装密码不会写入数据库。

发布时将服务模块置于工作台的 task_server/services 目录，将同名两个 systemd 单元安装到 /etc/systemd/system，执行 `systemctl daemon-reload` 和 `systemctl enable --now midscene-mobile-builds.timer`。应用内切换环境的 2.0.6 构建登记为 awaiting_qa_environment，等待真机环境核验与后续调度接通。

### 手机版 App 与 H5 环境核验

在工作台「UI 自动化 → 发包验收」选择复验环境，或在「开始测试」为智小白 3D 手机版指定运行环境。选「预发布环境（H5）」时，Android 核对 App 内「网页预发布」，iOS 核对「预发版环境」并保留原 App 测试开关。显式选择 H5 预发布时，即使初始选中，也会先关闭再启动 App 并回读网页环境。其他环境在发生切换时执行相同的重启核对。预检失败时，报告保留阻塞原因，业务用例暂停。

部署 Mac Runner 时，将 `mobile_app_environment.py`、`mobile_environment_guard.py`、`mobile_environment_anchors.swift` 和 `mobile_environment_settings.png` 放到对应的 `mac-midscene-runner.py` 旁。Android Runner 使用 Pillow 和本机 Vision；在该目录执行 `swiftc -O mobile_environment_anchors.swift -o mobile_environment_anchors`。在设备空闲时按原启动方式重启 Runner，核对心跳的 `mobile_environment_check` 为 1。iOS 还需要 WebDriverAgent 可建立会话。正式、测试和 H5 预发布分别记录复验批次。


Build 522 的 Android 开发者入口在设置页二维码右侧空白，短间隔连续点击 15 次。iPhone 13 在设置页连点二维码 8 次。H5 预发布使用正式账号服务，重启后须同时核验网页和 App 环境。设备所属 Runner 只从本机私有配置读取开发者授权。配置目录为运行用户的 `~/Library/Application Support/Midscene/environment-access`，Android 文件名为 `android-com.kfb.model`，iOS 为 `ios-com.kfb.3d`。目录权限 0700，文件权限 0600，由运行用户直接保存。授权值仅提交给对应 App 的授权页。Android 退出面板出现未保存提示时，Runner 点「立即生效」，回到业务页或登录入口后才冷启动。认证所需的正式手机号验证仍由 App 的正常授权流程完成。

### 指定手机版发包回归范围

收包任务从两个飞书打包群保存原始消息身份。在验收配置的 `release_regressions` 中登记业务和构建范围。例如 `[{"feature":"拼图","version":"2.0.5","builds":{"android":"522","ios":"234"}}]`。工作台从该账号的测试设计查出唯一适用需求，经飞书工作项核实后冻结两端各自的执行计划。手机号、分发密码及飞书凭据均使用现有服务和设备专用配置。

可为明确的手机版专项配置滚动匹配。用 `latest_notice` 代替 `builds`，其中包含 `platform`、完整的 `branch` 和整数 `min_build`，同时配置实际 App `version`、精确的 `notice_note`、飞书 `story_id`、`planning_version_id` 和允许的 `current_node_ids`。后台检查打包消息、所属需求、计划版本和真实 QA 节点，只选匹配范围内最新的构建。同一构建重复通知复用记录，同一个构建号指向不同包时停止派发。已下发的批次先处理。通用版本说明仍保留为收包记录。

Android「全局加载优化」可在上述专项规则中设置 `loading_probe: true`。工作台先覆盖安装并核对 QA 环境，用「掐丝珐琅」的稳定内容作为冒烟，冒烟通过后由逐页测量 Runner 记录 16 页的时序。旧截图脚本的瞬态断言仍按门禁排除。

Android 下载器在共用短链指向其他构建时，查找蒲公英「其它版本」中完全匹配应用版本与 Build 的唯一记录，再核对官方固定页的应用标识和系统。滚动专项遇到此类安装前阻塞时，允许在原批次补一次尝试，保留首轮失败证据。

Runner 随主脚本部署 `runner_mobile_overlay.py`、`scripts/mobile_android_overlay.py`、`scripts/mobile_ios_overlay.py` 及各端安装依赖。批次从 QA 冒烟开始。本轮安装分别核对 Android 安装包摘要及更新时间、iOS 安装前后的应用容器及版本。相同消息重复投递沿用原批次。若拼图页明确出现“数据加载失败”和“刷新重试”，且安装已核验，工作台可在原批次自动复测一次，保留先前失败的截图，沿用该批次自己的安装回执。

标准服务器发布包和安装脚本共用本目录的 `runtime-files.txt`。部署手机 Runner 时，按包内相对路径同步环境识别素材、安装模块和脚本。Mac 所需的识别程序仍按上文编译。重新打包使用 `bash deploy/package-server.sh`。

「逐页加载测量」由当前 Mac Android/iOS Runner 领取。将 runtime-files.txt 中的 runner_page_loading.py、mobile_loading_android.py、mobile_loading_ios.py、mobile_loading_ocr.swift 和 mobile_loading_flask.png 同 mac-midscene-runner.py 一起放入两个 Runner 目录。确认 Runner 空闲后分别用原来的 start-android.command、start-preview.command 启动。采集端需要 Pillow、macOS Vision / swiftc，Android 另用已有的 ADB、Midscene scrcpy-server 和 ffmpeg，iOS 使用 USB WDA 的截图流。Runner 心跳中 page_loading_probe 为 1 后，可在「需求生成测试设计」中选择对应真机运行 16 个页面。

## 指令生成、评审与指定包回归

工作项的需求描述与配置的 PRD 一同进入材料快照。已配置的 Figma 画板用文件、节点和版本取证。千问输出带材料编号的测试点、步骤和可观察预期。工作台核对缺失条款、画板引用和各端脚本校验结果，同步 AgileTC 后回读导出的 XMind 树。存在覆盖或执行缺口时显示为评审待处理。完整用例保存并核对后，先完成测试用例设计，再核对评审节点已开启、负责人匹配，完成测试用例评审。

可输入「用 Android Build 524 回归多色线盒」。工作台要求当前需求材料的 QA 回执与已归档的手机版构建消息一致，然后走指定设备的覆盖安装、冒烟和回归。显式指定构建的专项执行保留独立结果。发布流程原有冒烟门禁继续按所需平台汇总。

可在指定包指令中写「通过后关闭缺陷 #编号」。在该需求的命令策略中配置 `defect_close`，包含核实过的飞书状态键 `from_state`、`closed_state` 和正整数 `transition_id`。只有原缺陷已与同一 QA 需求、平台、脚本版本和失败断言绑定，并在较新构建上取得原断言通过的报告及附件，才写回复测证据。确认原单处于配置的可关闭状态后执行流转，最后回读原状态。已关闭的原单走读回路径，保留一次证据和一次状态流转。

## 材料预检与恢复

测试指令的预览会分别校验 PRD 链接的读取范围和 Figma 画板关联。将受阻任务保存后，验收定时器从原任务重新检查材料。任务号和指定构建选择一起保留。「我的版本」可打开原任务查看处理进度。

个别飞书需求使用不同设计字段时，在工作台命令策略中为该工作项配置 `figma_field`。画板文件仍沿用项目已有读取范围。个人授权模式的文档范围由 `MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS` 管理。登记后先回读正文。大画板按 Figma 同一文件、节点和版本等比导出，再通过工作台原图校验。

千问的指令识别、用例设计、失败取证分别读取 `ai_skills/prompts/workbench_*.v1.md`。阶段交接及回执要求见 `ai_skills/references/workbench_requirement_workflow.v1.md`。使用服务的模型配置运行 `python3 ai_skills/evals/run_workbench_command_evals.py`，检查真实模型对指定包、否定关单和模糊构建的解释。

### 发包验收自动复测和关单

工作台每分钟的发包验收任务查询飞书原缺陷当前状态。启用某条需求的自动复测时，在现有 `MIDSCENE_REQUIREMENT_COMMAND_POLICY` 中，对应项目和需求下填写 `"defect_retest_source": "app"` 以及原有 `defect_close` 的实际待验证状态、已关闭状态和流转 ID。需要工作台公开地址 `TASK_PUBLIC_BASE_URL` 或 `MIDSCENE_PUBLIC_BASE_URL`，以及已有的项目机器人、发包关联、缺陷规则和可执行设备配置。

平台自己提单后保存原批次和脚本版本。发现飞书原单待验证、同需求同平台的较新 QA 构建已关联且覆盖安装已核验后，工作台从原批次取出失败用例，对同一缺陷和修复构建创建一个复测批次。复测批次重新核验本次覆盖安装，防止两个分发包应用版本号相同导致误关。原断言通过并取得报告附件后，把报告写回原单并读取关单结果。设备或挂载异常、原断言失败和证据缺失会显示在「发包验收」对应构建下。历史缺陷需要能从原验收批次回读提单映射，跨端绑定不唯一的缺陷需要先补齐复测范围。

H5 缺陷需要独立的 QA 发布版本和业务验证凭据。标记为 `"defect_retest_source": "h5"` 的需求，以及标题标注 H5 的缺陷，会显示等待 H5 发布凭据。App 收包和覆盖安装无法证明网页修复版本已经发布。

上线时同步更新 Mac 的 `mac-midscene-runner.py` 和 `runner_mobile_overlay.py`。Runner 心跳上报 `mobile_defect_retest_overlay: 1` 后，才领取本次缺陷复测专用覆盖安装。普通发包验收继续按通知和设备去重。

#### HD 捏捏乐独立 H5 发布

`3d_sculptgl_master` 的 QA 部署成功记录通过现有 HTTPS 入口 `POST /hooks/qa/build` 上报。请求包含独立的 H5 发布 token、`project_key` 和 `h5_release`。H5 回执包含 `environment`、`module`、`revision`、`sequence`、`requirement_id` 和 `issue_ids`。模块用实际 CI 服务名，序号随该环境的部署递增，`revision` 用实际页面构建版本。服务端使用 `MIDSCENE_QA_H5_RELEASE_TOKEN` 验证发布服务身份。

在对应飞书需求的命令策略添加 `h5_retest_module` 和 `h5_retest_environment`。可用 `h5_watch_issues` 显示已有缺陷的等待项。平台提单的规则用 `h5_module` 标注服务，成功提单时保存原失败断言及 HD 批次。实际关单使用项目已有 `defect_close` 状态和流转 ID。复测沿用原 HD 设备与已安装 App。

H5 QA 页面在实际渲染的 WebView 中提供可访问文本 `QA H5 qa 3d_sculptgl_master <revision>`。业务用例结束时仍应停在目标网页。Runner 读取页面并在同次任务回传所见版本。App 装包通知、网页域名和流水线预期版本各自保留在对应的记录里。Mac 更新时需同时安装 `runner_h5_retest.py` 并核对心跳 `h5_webview_revision: 1`。

### 从版本进度首次关联 AgileTC 用例集

在 `MIDSCENE_REQUIREMENT_COMMAND_POLICY` 对应的飞书项目内，新增 `_version_case_sync` 版本配置。版本键使用飞书版本 ID。配置包含 `app_id`、可写的 `case_link_fields`，以及 `agiletc` 的 `product_line_id`、`biz_id`、`username`、`version_label`。已有需求的显式用例集绑定优先。

QA 从「需求进度」点击「生成并同步用例」后，平台校验版本、负责人、材料、覆盖与当前设计节点。若材料可用且设计节点已开始，按飞书需求链接查找 AgileTC 用例集，必要时调用内部 HTTP 创建接口。创建回执不明确时仅继续查找已有结果。平台沿用原有脑图同步、导出回读和飞书用例字段回写流程。按 PRD 生成且待视觉复核的草稿留在工作台。


### 发包验收中的指定需求专项

1. 在工作台搜索「发包验收」，展开手机构建，进入「指定需求专项」。核对打包通知中的分支、应用版本和 Build。平台按当前账号、应用和已完成的飞书需求设计核对执行资格。
2. 选择需求、测试手机和安装方式。当前安装版只校验版本和版本号。同版本有多个包时，使用覆盖安装并检查该轮安装回执。覆盖安装保留应用数据，恢复环境不会降级。
3. 机器装扮需要已选中 EPONE 或 EP7。每次只验证一种机型。检查当前设备页、两列模型和返回后的机型。不会换绑、切机或下发打印任务。去炫耀要求 QA 账号已有点亮的月挑战勋章，且微信已登录。保存会写入相册。微信与朋友圈停在预览，不向联系人发送，不发表。只有联系人列表时不算图片预览成功。
4. 提交后，后台冻结本轮脚本，沿用原队列和执行权限，首项通过才下发其余用例。进度可从同一构建的专项记录重新进入。专项单独记录，保留每阶段原报告，不推进飞书、发版验收或通知。恢复会再次核验原环境。没有环境回执或登录条件不满足时检查最后的批次，禁止根据订阅状态或已安装版本推断通过。

部署时需一并更新 `task_server/requirement_intake_http.py`、`task_server/services/` 中的 `mobile_qa_scenarios.py`、`mobile_qa_special.py`、`mobile_build_groups.py`、`mobile_release_replay.py` 和 `ui_batch_dispatch.py`。静态入口须先加载 `js/mobile-qa.js` 再加载 `js/ui-builds.js`。空闲检查要包括身份库同目录下 `mobile-qa-special.sqlite3` 中 `active_device IS NOT NULL` 的行，覆盖两个批次之间的短暂空档。升级后检查服务健康、手机心跳及实际提交到报告、恢复环境的全过程。

### 每日用例检查

部署 midscene-daily-case-design.service 和同名 timer 到 /etc/systemd/system 后，先在原服务账号及相同环境执行 `python -m task_server.services.daily_case_design` 预览。默认只读，不产生设计任务。确认扫描完整后执行 `systemctl daemon-reload` 和 `systemctl enable --now midscene-daily-case-design.timer`。定时器每天 12:30（北京时间）运行，停机后不补触发。停用使用 `systemctl disable --now midscene-daily-case-design.timer`，已进队的任务保留。

仅在配置的飞书项目内扫描本人当前负责的测试用例设计节点。使用真实版本、文档正文、匹配画板和已有用例记录核对。文档、画板或归属不清时提示，手动按描述或标题生成的入口保留。工作台版本列表上方展示上次扫描，个人可见。执行器重新检查节点并复用现有生成和审核流程，使用平台原有模型额度。仅每日新建且正式覆盖达标、审核无阻断的设计可以自动同步。同步后核对原库、链接和设计完成状态。只处理同一需求已激活、本人负责且独立复核通过的评审节点。保留原任务的人工确认要求。不下发冒烟或回归。

每日服务的 `MIDSCENE_DAILY_ASSIGNED_PRD=1` 只用于本人当前负责的设计节点。平台校验项目、需求、负责人和版本后，在当前任务内按正式文档字段的摘要读取同租户 Wiki 或 Docx 及内嵌内容。文档更换、跨租户、外链或节点归属变更都不沿用授权。未配置该选项时沿用原文档登记范围。完整长文档最多 120 张内嵌图片，保留单张、总字节和模型分批校验。不得截断超限材料继续交付。

工作台「测试指令 → 等待和暂停任务」从个人本地队列读取，飞书查询超时也可以查看。打开原任务可以暂停排队、等材料或等待评审的任务，再次进入可原地继续。正在生成、外部写入中或已被执行器领取的任务不可强停。真机批次使用「取消本次测试」，由执行器确认停止。
飞书冒烟已结束时，用户提交原指令后确认补跑。上轮批次必须全部结束，提交前后重新核对需求、版本和当前设备。当前结果只读取本轮，历史批次保留。没有证据时不沿用他轮通过结果，不重复完成飞书冒烟。


### 手动检查个人设计需求

在「我的工作台 → 我的版本」点击「立即检查并生成」。它和定时任务使用相同的账号、材料和交付条件。检查只负责发现需求和入队，生成及同步结果在原任务查看。只想查看已有检查回执时点击「刷新版本」。

手动和定时进程须使用同一个平台身份数据目录。手动请求不接收指定账号、需求或外链。服务进程退出会释放检查锁，页面显示中断时可重新检查。已创建的任务和历史链接不会重复提交。没有启用定时器的安装，如需使用手动检查，应确保主服务也已配置个人飞书项目、文档和设计策略。
