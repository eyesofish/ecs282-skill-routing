# 输入层的测试样例

这些案例由 C 为测试手写，不来自正式实验数据，也没有正确答案或真实候选 ID。
“合法”指符合 [共享 Schema](../../../contracts/case.schema.json) 和 [案例合同](../../../specs/001-mock-experiment-runner/contracts/cases.md)。

- `case-with-note.jsonl`：六个必需字段，加一个 source_note。用于第一条“读取后重新序列化，备注还在”的测试；history 为空，先只观察一个变化。
- `case-with-extras.jsonl`：为后续测试准备，包含顶层备注、history 消息扩展、嵌套对象/数组/布尔/null，以及整数 9007199254740993。这个整数不能被 float64 精确表示，可以发现往返转换时的精度丢失。

文件是 UTF-8、无 BOM，一行一个完整 JSON 对象。case_id 与 task_id 使用测试编号，split 为 dev；请求文本只用于检查程序行为，不需要调用检索或模型。

五个禁止答案键 skill_names、gt_skill_ids、core_gt_ids、relevance、answer 均不出现在案例对象中，包括嵌套对象。

以后测试非法输入时，从合法样例复制一份、每次只改一个目标字段。不要在这里保存真实 API 密钥或把答案混进输入。

2026-11-14：这两份样例及 `examples/cases.dev.jsonl` 的三条开发案例已通过共享 Schema 和额外输入规则的本地检查。先确认 Schema 合法，再实际观察旧 Go 加载器拒绝普通扩展（Red）。后续已实现输入层，简单备注与复杂扩展往返测试均通过（Green）；读取成功不代表真实检索质量。
