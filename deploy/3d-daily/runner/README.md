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
