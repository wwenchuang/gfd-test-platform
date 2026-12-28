# 每日冒烟的启动保护

适用已安装每日执行适配器的 Mac。现有 Runner 每次处理平台 UI 任务都会加载
`zxb_daily_1216/release_runtime.py`。依赖 Runner 原有的导航模块、本机 OCR 程序、
`approved.json` 任务摘要和各用例适配器。三个源文件不能代替整套 Runner。

1. 在工作台核对两端没有在执行、待调度或远控的任务。备份原目录和本机策略。
2. 在对应 Runner 根目录的 `zxb_daily_1216` 下先安装 `frame_ocr.cjs`、`entry_guard.cjs`，最后原子替换 `release_runtime.py`。保留现有白名单和其他适配器。
3. 本机私有的 `entry_policy.json` 用 android 或 ios 作键，每项提供 device（该手机的完整标识）、cases（该机允许保护的用例编号）。本轮华为仅 D41、D44、D42，iPhone 仅 D44、D15、D43。iOS 还需已获授权的 camera 值 allow。没有策略时沿用原处理。不要将本机权限或设备配置提交到 Git。
4. 已启动的服务下次接单自动加载。可用 `launchctl print gui/$(id -u)/com.midscene.runner.android` 和对应的 `com.midscene.runner.ios` 核对进程。仅在服务已注册且停止时用 `launchctl kickstart gui/$(id -u)/com.midscene.runner.android` 或对应 iOS 标签启动。确认工作台心跳及预检就绪再派发。
5. 从平台报告核对弹窗消失后的画面、实际业务断言和原始日志。升级仅选择「下次再说」，成就仅关闭，系统权限仅核准智小白 3D 相机。D44 仅筛选指定设备历史，不改设备或打印。无法唯一定位、重复遮挡或超时应停止。回退时先停用本机策略，空闲后恢复备份。

本地检查用 `node --test tests/daily_entry_guard.test.cjs` 和 `python3 -m pytest -q tests/test_daily_entry_outcome.py`。模拟检查不能替代真实设备回执。

## 每日回归环境

定时及定时页手动执行共用 `deploy/3d-daily/run.py` 的 `batch_request`，显式要求正式环境。
两个调度器都从 `deploy/ui-schedules/dispatch.py` 进入，iOS 的 `nightly.py` 导入共用文件。
空闲时备份并原子替换共用脚本，复核文件摘要。下次任务直接生效，不需要重启平台或修改计划。
原任务未指定运行环境的批次不能复用为正式环境证据。专项测试的环境仍由专项请求指定。

华为还要在空闲时备份 Runner 根目录的 `mobile_environment_guard.py`，替换为仓库同名文件。
先核对本机已注册的服务和设备，确认无正在执行或等待的任务，再用
`launchctl kickstart -k gui/$(id -u)/com.midscene.runner.android` 重载并核对心跳。
环境预检早于业务用例，升级提示必须在此阶段核对原生窗口、四项控件和两个按钮位置。
只在已确认的华为机上点击「下次再说」，每次启动最多一次，复查返回目标应用后再继续。

首条检查应有冷启动后的正式环境及登录回执。安卓同时核对接口与 H5。
后续同批用例可指向首条核验任务。只看到目标环境、报告的「测试环境」栏目名、
QA 服务器地址或任务提交成功，都不能代替 App 的实际环境回执。
本地验证用 `python3 -m pytest -q tests/test_daily_ui_schedule_workers.py tests/test_mobile_environment_activity.py tests/test_mobile_app_environment.py`。

### D41 分盘和 D44 打印记录

- 只处理华为 D41 和双端 D44。由发布流程读取已发布的原始 YAML，调用
  `revise_daily.migrate(source, platform, key)`，校验原文件摘要、变更步骤、
  静态检查和可执行性。源文件漂移时停下核对，禁止拿其他用例替代。
- 空闲时先备份适配器与白名单。安装同目录的 `revise_daily.py`、
  `daily_evidence.py`、`entry_guard.cjs` 和 `release_runtime.py`。以各端实际
  执行 YAML 的 tasks 计算 `release_runtime.task_key`，在本机 approved.json 对应
  平台中新增 D41:sample2 或 D44:sample2，保留在用的旧摘要。iOS 启动包名由平台
  转换，不能套用 Android 的执行摘要。离线调用 configure 核对设备、策略及返回版本。
  Runner 每次执行重新读取，无需重启。缺任一文件或摘要不一致时禁止发布。
- D41 以校准过的 UI 样本核对收藏、分盘、尺寸及用料。样本变化时需核实详情和历史截图，
  不用当前页面数据自动更新预期。D44 要求指定设备首屏存在显示名不同的对照行。
  显示名只用于界面比较。执行器从筛选前、只看本人、重置后三个断言提取独立截图，
  校验可见记录的编号、用户名、顺序和时间，保留 daily-evidence.json。没有独立截图、
  数据不足或识别失败均不能通过。不能由昵称推断服务端用户身份。
- 在工作台使用正式环境的隔离候选逐端验证，回读批次、原件摘要及用例报告。
  通过后用平台的版本备份和发布锁更新原用例，核对 latest_selection 只变更目标摘要，
  保留定时配置、暂缓项和旧报告。异常时恢复原 YAML、适配器和白名单并复查。
- 本地运行 `python3 -m pytest -q tests/test_daily_dynamic_evidence.py tests/test_ui_report_presentation.py`
  和 `node --test tests/daily_entry_guard.test.cjs`。定时列表和报告提供排查建议，不覆盖原执行结果。

`sample2` 任务只对取图或识别失败重取一次，耗时超过 4.2 秒的画面不能提供点击坐标。
升级提示复核如跨过时限，必须重新取得两帧相符的新画面。重试不重新执行点击，重复弹窗、
权限不符、取消或持续取图失败时停止。D44 在筛选前缺少对照样本或识别失败计受阻，
保留原失败日志。进入业务断言后仍按实际执行结果统计。

仅 iPhone 的 D44 动态样本在打印记录页允许单次文字识别最多 10 秒。
超过 4.2 秒后必须重新抓取整屏，两张原图逐字节相同且新图在 4.2 秒内取得，
才能将识别结果用于新图。两次独立识别仍须匹配同一控件和位置。
失败时最多再取一轮图，未确认就停止。原始三张业务断言截图仍独立审核。
执行器每次进入新任务都会加载适配器，替换前需确认该端空闲并保留旧文件，无需重启常驻服务。
