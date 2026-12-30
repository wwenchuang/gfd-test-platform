# PC 网站验收

此执行器只适合**管理员审核过的只读 QA 站点**。它没有用户登录态，也不使用真实业务账号。每条用例启动一个独立的 Chromium。每个页面必须返回与配置完全一致的 `X-QA-Build` 响应头，用来确认测试构建。访问其他源、未登记的路径、重定向、写请求或不匹配的构建时停止执行。请使用脱敏测试数据，避免把含有私密内容的页面纳入截图范围。

## 准备 QA 站点与场景

提交和每条用例启动前都核对站点。HTTPS 主机名需包含独立的 `qa` 或 `test` 标识，例如 `qa-portal.example.com`、`portal-qa.example.com`。不能同时带有生产或预发布标识。保留本机带端口的回环测试地址。页面仍须返回匹配的 `X-QA-Build`。站点或资源如有 `X-QA-Environment` 响应头，其值须为 `qa` 或 `test`。发生冲突时立即停止，避免继续操作页面。

将 `sites.example.json` 复制到平台发布目录以外的只读配置文件。示例域名不可访问。管理员应使用实际的专用 QA 域名、平台应用 ID、飞书项目标识、需求 ID、规划版本 ID、构建 ID 和场景来替换示例。需求和版本 ID 使用十进制字符串，关联以管理员核对的配置为准。运行不会更新飞书。

- `origins` 是获准的源列表。仅允许 HTTPS。开发机隔离验证时也支持带端口的 `http://127.0.0.1`，部署到服务器时不要配置本地管理端口。为 worker 设置仅能访问这些 QA 源的出口策略。禁止生产源、内网管理地址和会改变业务状态的 GET 接口。
- 每个 `sites` 项绑定一个应用、需求、规划版本和构建，`id` 唯一。不同场景可共用同一站点。每次更新配置，平台会重新计算指纹。已排队的任务不会切换到新包，查看旧报告时仍保留原构建和步骤。
- `paths` 逐项列出页面和静态资源的绝对路径，包含必要的固定查询参数。仅放行同源 GET。使用未压缩的响应，脚本和样式应返回正确的 MIME 类型。无法隔离到该范围的登录、上传或跨域流程不适用。运行时不接受用户输入的网址、选择器、脚本、请求头和凭证。
- 场景起点为 `path`。每个步骤的 `target` 是页面上唯一的 `data-testid`。使用 `click`、`fill`、`select` 执行操作。使用 `assert_text` 核对去除首尾空白后的完整可见文本，`assert_value` 核对输入框的值，`assert_visible` 核对业务元素可见，`assert_checked` 核对勾选状态。除点击、可见和勾选检查外均需 `value`。每条用例以断言结束，优先检查实际业务结果。用例和预期内容会在报告中显示，禁止写入密码、令牌、个人数据。
- 配置一到三条 `smoke` 和至少一条 `regression`。冒烟通过率达到 50% 才执行回归。预检、站点访问和执行环境受阻时停止，后续用例显示未执行。冒烟出现失败后即使回归通过，最终仍标注失败。

## 部署和自检

1. 平台和 worker 使用相同的部署代码、Python 虚拟环境、账号权限库和本地数据库目录。将 `MIDSCENE_WEB_ACCEPTANCE_CONFIG=/etc/midscene/web-acceptance.json` 同时配置给两者，文件由管理员维护，仅授予服务账号读权限。平台主服务按现有空闲发布窗口加载，避免打断已有任务。
2. 在隔离的构建环境中安装项目锁定的 Playwright 依赖和 Chromium 及 Linux 依赖。示例服务使用 `PLAYWRIGHT_BROWSERS_PATH=/opt/midscene-browsers`。构建时可运行 `PLAYWRIGHT_BROWSERS_PATH=/opt/midscene-browsers ./node_modules/.bin/playwright install chromium`。服务账号应可读取依赖并运行 Node。Linux 必须支持非特权 Chromium 沙箱。
3. 核对 `midscene-web-acceptance.service` 的目录、用户、环境文件和资源配额。以服务用户在项目根目录执行以下命令，只打开空白浏览器，不领取任务、不访问站点。

```sh
MIDSCENE_ENV_FILE=/opt/midscene.env \
MIDSCENE_WEB_ACCEPTANCE_CONFIG=/etc/midscene/web-acceptance.json \
PLAYWRIGHT_BROWSERS_PATH=/opt/midscene-browsers \
.venv/bin/python -m task_server.services.web_acceptance_worker --check
```

4. 自检通过后，在空闲窗口安装独立服务并检查状态。

```sh
sudo install -m 0644 deploy/web-acceptance/midscene-web-acceptance.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now midscene-web-acceptance.service
systemctl status midscene-web-acceptance.service
```

5. 使用拥有该应用 `ui.view` 的账号打开页面，核对站点、版本和构建。提交还需 `ui.execute`。每次执行前重新检查权限、配置和构建。重复发送同一请求只返回原任务，重跑异常任务需新请求编号，原报告不变。暂停服务前先确认没有活动任务，再执行 `sudo systemctl disable --now midscene-web-acceptance.service`。直接停止会中断当前浏览器，任务超时后显示中断，不会自动重放。

## 容量和诊断

与身份库同目录的 `web-acceptance.sqlite3` 独立存放记录和失败截图。一次仅启动一个浏览器，一个账号或站点同时只接受一个排队或执行任务。单用例最多 50 秒，整轮达到 15 分钟后不再启动下一条。排队超过 30 分钟或运行中 90 秒未续期时显示中断。worker 扫描时清理创建超过 30 天的终态任务及对应截图。单图上限 1 MiB，截图合计上限 256 MiB。容量不足时仍保留步骤。截图遮盖输入框、可编辑元素和带 `data-qa-private` 的元素。其他内容应由站点事先脱敏。

在具备 Playwright、Chromium 和本机回环端口权限的测试机，可在仓库根目录运行 `WEB_ACCEPTANCE_BROWSER_TEST=1 python3 -m pytest -q tests/test_web_acceptance.py`。测试只使用临时身份库、临时配置和两个本机模拟站点，核对实际成功、失败截图、重跑、外链和写入拦截等场景。

## 安装目录与升级

主安装脚本通过 `deploy/install-delivery-assets.sh` 把执行器和单元模板放在运行目录的 `deploy` 子目录。单元模板只作为部署文件提供，实际启停由管理员负责。在独立构建目录放入与主源码同版的 package.json 和 package-lock.json，使用 `npm ci --include=dev` 安装锁定版本。将构建好的 node_modules 放在运行目录根下或在独立服务中指定 NODE_PATH，确保 require('playwright') 能找到同一版本。不要在有业务进程运行的共享依赖目录里重装。Chromium 与浏览器依赖也需提前安装。变更测试配置后，对运行任务按原版本结束或受阻处理，检查场景列表和任务回执后再启用新版。

最后一步业务断言在页面请求结束后需要连续满足 400 毫秒，等待最多 5 秒。确认期间只读页面。每个场景放在隔离浏览器上下文里，最多运行 50 秒，15 分钟后不领取本任务的新场景。重试保留原任务，且需要同一构建和同一个场景配置摘要。需要等待异步任务数分钟、跨域授权或有业务写操作的页面，先另外核对测试环境及真实业务前提。

## 需要人工登录的 QA 用量统计

需求 7203799106 使用单独的本机 PC 采集流程。原来的无登录服务器任务仍按上面的同源、只读、构建响应头规则运行。不要把账号、浏览器状态或认证请求放进 sites.json。

1. 在项目根目录配置锁定的 Playwright 和 Chromium，执行 `node deploy/web-acceptance/ai-usage.cjs`。
2. 在临时浏览器手动登录 QA 门户，点击 3D 运营中心的「前往」。脚本在统计页加载时核对实际 app.js 内容摘要，仅允许固定 QA 域名和约定的只读统计查询。会话结束后关闭临时浏览器。采集面向近七天有已识别调用的样本，跨日、汇总变动、前端版本变化或登录失效时请重新核实条件。
3. 进入工作台「更多工具 → PC 网页测试」，导入执行器生成的 usage-7203799106-*.json。文件只含数值对、时间和版本信息，仍属于内部测试数据。不要上传其他文件。没有符合条件的业务样本时，相关场景展示为未核。
4. 服务器按本人的应用权限、固定数值结构和构建摘要进行校验，独立复算趋势、分组、明细和总计。相同文件重复导入不会新增一份。最近五份显示在本机验收区。回执是可编辑的本机文件，不证明真实来源，禁止计入服务器执行通过率、发布签收、计费结论或飞书自动回写。更新目标构建时在审核页面、接口及计价口径后一起更新两侧摘要。

## 仅在 QA 启用 NPS 入口检查

以往只有配置通用站点后才可启动 PC 服务。NPS 后台需要登录，登录后还要跨域查询，不适用通用站点的免登录 GET 规则。管理员可用专用开关独立启用 NPS。服务只能访问固定的 QA 首页和入口脚本，在禁用脚本的隔离浏览器中核对应用标题及挂载点，并校验总览和反馈路由。脚本文件名中的构建标识仅供排查。登录后的列表和后台接口核对仍使用本机临时会话。

1. 依照上面的依赖要求，先以服务账号检查项目目录、浏览器和网络。预检命令不领取任务，也不带登录信息。若已有通用配置，保留配置，文件损坏时先修复。
2. 仅在 QA 主机服务空闲、已备份且没有尚未处理的队列时安装。检查现有服务及覆盖配置，保留主机已有设置。以下示例用于首次启用。

~~~sh
export MIDSCENE_WEB_NPS=1
export MIDSCENE_WEB_ACCEPTANCE_CONFIG=/etc/midscene/web-acceptance.json
export PLAYWRIGHT_BROWSERS_PATH=/opt/midscene-browsers
.venv/bin/python -m task_server.services.web_acceptance_worker --check
node deploy/web-acceptance/run-case.cjs --nps-entry
~~~

只有返回 `reachable` 才继续首次启用。配置缺省时仅允许跳过不存在的默认通用站点文件。

~~~sh
sudo install -m 0644 deploy/web-acceptance/midscene-web-acceptance.service /etc/systemd/system/
sudo install -D -m 0644 deploy/web-acceptance/20-nps.conf /etc/systemd/system/midscene-web-acceptance.service.d/20-nps.conf
sudo systemctl daemon-reload
sudo systemctl enable --now midscene-web-acceptance.service
~~~

3. 查看「PC 网页测试」与「NPS 联测 · QA」。心跳超过 90 秒会显示离线。服务正常时每 15 分钟复核网页入口，受阻时约 1 分钟后重试。通用任务有单独的队列和心跳，NPS 入口可用不代表后台数据通过核验。
4. 首次启用失败时先确认没有已领取的任务，停用新服务，恢复备份的单元、覆盖配置和程序，重新加载服务定义，按先前状态恢复。无需重启手机回归或接口定时服务。

## NPS 总览与反馈记录的本机验收

适用需求 7227905793。在装有项目锁定版 Playwright 和 Chromium 的本机执行 `node deploy/web-acceptance/nps.cjs`。请在新开的独立窗口登录 QA 并进入 [NPS 总览](https://qa-system3d.wisebeginner3d.com/#/npsOverview)，使用默认日期与全部平台。总览需要有曝光和有效评分样本。若要核对关键词，可预先将测试反馈里的非敏感标记放入环境变量 `MIDSCENE_NPS_KEYWORD`。请勿填入凭证或个人信息。

- 采集器在当前页核对总览与明细、关闭和有效评分、平台筛选、明细分页、详情和重置。总览的 APP 推荐 NPS 与反馈页的全部评分 NPS 分开计算。采集期间请勿修改数据或手工操作该窗口。
- 登录后，采集器仅放行页面所需的 QA 静态资源和五类只读查询，核对总览、问卷规则、反馈汇总、明细和详情的响应与业务码。不会提交问卷、导出数据或修改配置。独立入口关闭自己的临时浏览器，不导出登录态。
- 当前目录生成仅本人可读的 `nps-7227905793-*.json`，只保留固定检查项、数值、时间和脱敏结论。任何缺失的接口、受阻或无样本项目都不计为通过。进程退出码 0 表示所执行检查均通过，1 表示出现不一致，2 表示有未完成或跳过项。此回执只用于本机复核，请勿导入 AI 用量回执或用于自动签收。
- 已有独立 Playwright 入口可在禁用下载和 Service Worker 的临时会话中调用 `await require('./deploy/web-acceptance/nps.cjs').run(page,{keyword})`。传入已登录的总览页，调用结束后由外层管理浏览器。离线自检可运行 `node tests/web_nps_page_check.cjs` 和 `node tests/web_nps_run_check.cjs`。

### NPS 专项样本及对账

已取得本轮 QA 写入授权、仅使用 QA 测试白名单账号时，可在项目根目录从交互终端运行以下命令。账号和验证码在终端隐藏输入。命令会留下 22 笔 QA 反馈，未取得授权时应只使用上面的网页只读入口。不要将回执、凭据或账号写入仓库。

```sh
export MIDSCENE_NPS_SAMPLES="$(mktemp -d)/nps-samples.jsonl"
PYTHONPATH=. python3 deploy/web-acceptance/nps-qa.py --qa-samples --receipt "$MIDSCENE_NPS_SAMPLES"
```

确认全部 22 笔都返回 accepted 后，在同一终端执行下列命令。若有部分失败，保留回执核实已写入的样本。不要通过更换文件名重复提交。PC 只读复查可多次使用同一份完整回执。

```sh
export MIDSCENE_NPS_KEYWORD="$(python3 -c 'import json,os; print(json.loads(open(os.environ["MIDSCENE_NPS_SAMPLES"]).readlines()[1])["sample"].rsplit("-",1)[0])')"
node deploy/web-acceptance/nps.cjs
```

- 每个终端类型复用本轮独立会话标识，先验证 3 笔，至少 2 笔通过才继续。未知提交结果、登录身份不符、重复触发编号等情况会停止。授权仅适用于固定 QA 域名，不切换业务环境。
- 手机与平板合计 21 个入口组合，另有一次手机印章重复触发。按样本标记逐笔核对端别、功能、位置、评分档、标签和规则版本。页面按批次逐页核对 22 条，检查问卷、端别、类型、分数、评分档和标签。重复、缺失和错位均会标出。按提交日核对反馈趋势。总览其余指标按曝光日，跨日不一致需进一步核实。日期边界检查只对本批次标记生效。
- 常规采集不向后台写入数据。含新增反馈的页面刷新、导出、第三方问卷和真机操作另行验证，不计入这组只读检查。入口依赖人工登录，本机回执不修改工作台、飞书节点或已有执行结果。

### 在 NPS 原任务核对联测回执

打开「我的工作台」中的 NPS 测试指令，查看「NPS 联测 · QA」。此入口限定需求 7227905793、规划版本 7185490258、V2.1.0 和用例集 3806。只有本人已提交的移动端冒烟任务可以关联。查看需要接口查看权限，操作还需要 UI 和接口执行权限。其他需求的执行策略保持原样。

历史人工协助、接口样本和后台核验各自显示。原任务不重新下发，飞书节点和移动端业务结论不变。历史样本已绑定的任务不能预约第二次写入。展开历史可查看设备、提交或关闭时间、页面刷新差异和两次后台逐项记录。

新任务需在说明中指定 QA 白名单账号。核实业务测试授权后点击「预约接口与后台」，在具备仓库 Python 依赖、Playwright 和 Chromium 的本机执行下列命令。将 ID 换为工作台给出的 64 位任务编号。首次执行会产生 22 笔 QA 样本，须在独立窗口登录工作台并在本机终端确认。请勿传入密码或验证码作为命令行参数。

~~~sh
node deploy/web-acceptance/nps-workbench.cjs "$ID" --listen
~~~

后台需要独立登录。可点「暂缓后台核对」，不阻塞移动端或接口。点「仅补测后台」后按下列命令操作，只会读取原批次。如本机没有原始样本文件，执行器从工作台读取同一批脱敏记录。工作台登录最多等待 30 分钟。监听只针对当前任务，最多等待预约 10 分钟。预约后会先检查 QA 接口网络，通过才领取写入任务。后台独立登录最多等待 10 分钟。后台预检未完成时显示待登录或受阻，不能作为整体通过依据。

~~~sh
node deploy/web-acceptance/nps-workbench.cjs "$ID" --pc-only
~~~

本机断点位于 ~/.midscene-nps 下按任务分隔的私有目录。接口写入中断时只补传原回执，缺少完整文件或领取凭证时停下核对。请勿删除断点后重发。后台只读核验超时 15 分钟后可以再次预约。平台不保存管理员登录会话。历史导入只接收冻结的脱敏证据，按原批次和内容摘要校验，禁止借其他任务复用。工作台只负责任务、权限、证据管理，执行时本机仍需有人启动和登录。
