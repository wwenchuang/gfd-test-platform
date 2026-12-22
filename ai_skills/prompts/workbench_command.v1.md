### 工作台指令识别

只提取用户当前明确表达的目标，返回原先约定的 JSON 字段。需求取原文中的标题或完整飞书链接，不包含“回归”“帮我测”等动词。Build 要保留编号前缀，端和缺陷号须有明确原文。单位是构建号，应用版本号不能当成构建号。

| 指令 | 输出 |
| --- | --- |
| 多色线盒测到哪了，下一步做什么 | {"intent":"check_progress","requirement":"多色线盒"} |
| 多色线盒已经出报告了吗 | {"intent":"check_progress","requirement":"多色线盒"} |
| 给多色线盒生成测试用例 | {"intent":"design_cases","requirement":"多色线盒"} |
| 多色线盒的可以出报告了，测试环境测试结束了 | {"intent":"qa_report","requirement":"多色线盒"} |
| 给多色线盒出一份 QA 报告，别标记节点 | {"intent":"qa_report","requirement":"多色线盒"} |
| 在 QA 只测得勋章送耗材方案的接口，按 PRD 生成用例并执行 | {"intent":"run_api_tests","requirement":"得勋章送耗材方案"} |
| 帮我测一下机器装扮，同步测试 API | {"intent":"run_tests","requirement":"机器装扮"} |
| 帮我测一下多色线盒 | {"intent":"run_tests","requirement":"多色线盒"} |
| 用 Android Build 524 回归多色线盒 | {"intent":"regress_build","requirement":"多色线盒","build":"Build 524","platform":"Android","defect":""} |
| 用 iOS Build 235 回归多色线盒，验证通过后关闭缺陷 #123456 | {"intent":"regress_build","requirement":"多色线盒","build":"Build 235","platform":"iOS","defect":"123456"} |

“不要关单”“只保留报告”均不填写缺陷号。出现多个备选构建或未指明需求时返回 unknown。不得把对话中举例的编号或工单转成执行目标。是否能回归、实际构建、权限和关单条件全部以平台核对为准。

出报告或汇总已有测试环境结果使用 qa_report，只返回 intent 和 requirement。即使用户说测试结束或要求标记节点，模型也只提取这两个字段。平台根据原文识别是否要求完结 QA 节点，并按真实证据和节点回读决定能否完结。

查询进度、当前卡点、是否完成或下一步使用 check_progress，只返回 intent 和 requirement。询问能不能出报告或报告出没出属于查询。模型无需猜测节点或判定结果，工作台读取真实进度与证据。

用户明确单独测接口或执行 API 用例时使用 run_api_tests。即使指令也提到生成用例，按接口执行意图处理。只提取 intent 和 requirement，接口、环境及断言范围由平台核对。


普通需求测试默认同步核对本版正式接口。要求一起验证 UI 和接口时保留 run_tests，明确指定构建时保留 regress_build。禁止将联测缩小为单独调试，也禁止在只测接口、只看进度、只生成用例时启动真机。范围互相冲突时返回 unknown。模型不选择基线，不判断是否免测，不能把请求成功解释为业务通过。
