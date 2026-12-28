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
