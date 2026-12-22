# 测试平台三项业务能力 Implementation Plan

> **For agentic workers** Use subagent-driven-development or executing-plans to deliver these tasks independently, then verify their integration in the existing workbench.

**目标** 从需求与发版进入，能追溯用例参考资料、查阅真实截图差异、对明确构建执行网页验收，并知道缺什么材料、下一步找谁处理。

**架构** 复用登录、应用权限、需求版本标识、任务与报告。业务解释交给现有生成 Skill，来源有效性、图像算法、浏览器动作、门禁、权限、审计和重试使用平台服务。只读取原有移动端执行证据。网页执行进程独立启停。

**技术栈** Python 任务服务、SQLite、Pillow、Playwright、原生工作台组件。先在隔离库和本地站点验收，保留正式回归和历史结果。

实测记录见 [交付检查与上线条件](../../reviews/2026-12-14-workbench-delivery.md)。复跑全部专项及本机浏览器联调请执行 `bash scripts/verify-workbench-delivery.sh`。以下勾选记录本地实现。QA 已于 12 月 14 日发布，真实业务验收状态与后续条件见交付检查及 CODEX_STATE.md 的发布记录。

## 1. 从已确认的交付记录提取业务经验

- [x] 在 tests/test_delivery_knowledge*.py 先验证来源、撤回、权限、重复回执、补录、来源失效，以及缺失资料时的正常生成。
- [x] 用 task_server/delivery_knowledge_http.py、知识服务和已确认回执接入。历史经验按应用隔离并标注来源和版本，检索结果不替代最新 PRD 和原有审计。失败可从真实回执补录。
- [x] 在 js/ui-practice-knowledge.js 和 js/delivery-knowledge.js 单列历史参考，提供筛选、补录、分页和撤回。验证撤回后不会再次出现。

## 2. 移动端视觉回归

- [x] 在 tests/test_visual_regression*.py 验证同应用、同端、同用例及步骤关联，拒绝无原图和越权审批。覆盖遮罩、尺寸变化、重复扫描和损坏图像。
- [x] 在 task_server/visual_regression_http.py 及服务实现审核基准、按原图像素忽略动态区域、比较和撤销。deploy/visual-regression 提供定时只读扫描原执行证据的方式。
- [x] 在 js/visual-regression.js 查看候选、配置基准、对比原图和差异，区分有变化、不可比和处理失败。任何操作都不启动真机。

## 3. PC 网页冒烟和回归

- [x] 在 tests/test_web_acceptance*.py 用本地站点测试成功、断言失败、环境阻塞、防重复、权限、重试和离线。确认冒烟通过率不足 50% 时回归未执行。
- [x] 由 task_server/web_acceptance_http.py、服务和独立 worker 只执行 deploy/web-acceptance 中管理员审核的绑定场景。按应用、项目、需求、版本、构建与脚本修订保留结果，禁止页面提交网址和代码。
- [x] 在 js/web-acceptance.js 审核预览后提交，查看两阶段计数、失败步骤、截图、原任务与重试。缺场景或进程时展示配置提示，不能显示已通过。

## 4. 工作台和验收

- [x] 在 tests/workbench_delivery.test.js 覆盖访问控制、导航、表单、错误和移动布局。js/workbench-delivery.js 处理会话切换、加载和网络异常，css/workbench-delivery.css 适配宽窄屏，task-manager.html 加载带版本的静态资源。核查 task_server/requirement_design_http.py 注册、access_control.py 权限及 response.py 请求体限制。
- [x] 验证全量静态检查与受影响模块。独立记录离线、服务联调和线上验证的结果，列明部署条件、真实站点及 QA 未验证项、回退方法。

```sh
for module in delivery_knowledge visual_regression web_acceptance; do
  python3 -m pytest -q tests/test_${module}*.py || exit 1
done
node --test tests/workbench_delivery.test.js
python3 -m py_compile task_server/services/{agent_service,yaml_service,yaml_executable_scorer}.py
python3 tests/backend_static_checks.py
python3 tests/frontend_static_checks.py
git diff --check
```
