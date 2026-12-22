# 真机截图视觉回归

## 工作方式

页面使用当前登录用户的私有真机报告。需要查看 UI 测试权限，批准、撤回和比较需要编辑 UI 测试权限。打开列表、取图、比较和后台巡检均核对用户及应用权限，管理员也只读取自己所属的截图。接口不接受上传、URL 或文件路径。

从已归档且结束的 Android 和 iOS 尝试筛选成功或失败的实际业务步骤。排除预检阻塞、未执行业务、没有运行编号、没有设备及快照归属不一致的记录。提取 Runner 标注步骤名的 PNG / JPEG，或从私有 Midscene 回放中只解析可定位的步骤原图。不会加载 HTML 里的脚本和外链。没有名字或无法唯一定位的截图显示缺证据提示。单张图最多 5 MiB、600 万像素，长边不超过 5000 像素，每份回放最多 24 MiB、60 个可定位步骤。超限时保留缺口提示，不发起网络请求补图。

只有成功尝试的截图能经人工批准成为基线。用户、应用、端、用例、脚本修订和步骤必须对应，同名重复步骤按回放中出现的顺序和次数区分。更换脚本修订需重新核对截图。尺寸不同时不缩放、不拉伸，同一步骤可分别保留不同尺寸的基线。撤回立即停止后续巡检，再确认可建立一份新的基线。

差异图标红任一 RGB 通道变化超过 24 的像素，灰蓝色为忽略区域。最多 8 个矩形，重叠部分只扣一次，合计不得超过原图的 30%。差异率按未忽略像素计算，严格超过人工选择的阈值才提示变化。阈值范围 0 至 5%，建议从 0.5% 开始。低于阈值只说明图像变化较小。业务执行的结果始终保留，视觉结果不会确认飞书节点、提交缺陷或将失败改为通过。

## 安装和核验

依赖现有平台 Python 环境及 Pillow。部署主程序注册视觉回归接口后，再根据主服务实际使用的工作目录、帐号、环境文件和 Python 解释器核对本目录中的服务文件。两者必须解析到同一个私有执行库。以下示例适用于平台目录 /opt/midscene-task-platform、帐号 midscene 和目录下的 .venv 环境。仅检查时执行前两项即可。

```bash
cd /opt/midscene-task-platform
.venv/bin/python -B -m pytest -q tests/test_visual_regression.py
systemd-analyze verify deploy/visual-regression/midscene-visual-regression.{service,timer}
sudo install -m 0644 deploy/visual-regression/midscene-visual-regression.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now midscene-visual-regression.timer
systemctl list-timers midscene-visual-regression.timer
sudo journalctl -u midscene-visual-regression.service -n 20 --no-pager
```

在工作台中先选取一张已确认的真机截图，再批准基线。后台巡检只读取归档数据，不会启动真机测试。在授权环境需要立即复查已有归档时，可以单独执行以下命令。无需重启主服务。

```bash
sudo systemctl start midscene-visual-regression.service
sudo journalctl -u midscene-visual-regression.service -n 10 --no-pager
```

每轮结束约 10 分钟后再启动。检测到尚未结束的 UI 批次时延后。每次优先选择最久未巡检的 10 个基线，每个检查近 30 天内该样本之后最近 200 次已归档同端用例尝试，每轮每基线最多生成 4 份新结果，约 40 秒后停止领取下一项。检查时复核原基线审批账号仍有权限。正常日志只包含状态和数量。deferred 表示当前有未结束任务，partial 表示权限、截图或检查异常，具体原因看工作台。定时器未启用时仍可手动复核，应以巡检时间判断后台是否工作。

执行库仅以只读模式打开。独立数据文件 visual-regression.sqlite3 与执行库同目录，创建权限 0600。每人最多 20 条有效基线。候选定位信息最多 600 条，有效期一天。撤回的基线、检查记录与去重凭证保留 30 天。每人最多保留 150 条结果，实际图和差异图共最多 96 MiB，达到任一上限即优先回收最早的结果。有效基线保留到撤回。默认页大小下独立库限制 512 MiB，空间不足时返回错误，不清理原报告。定时器停用后过期回收也随之停止。

暂停或回退时先停用定时器，保留视觉库和原平台证据。无需停止正在执行的真机回归。

```bash
sudo systemctl disable --now midscene-visual-regression.timer
systemctl is-active midscene-visual-regression.service
```
