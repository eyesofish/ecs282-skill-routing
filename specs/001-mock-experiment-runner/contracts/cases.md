# 案例文件合同 v1（草案）

适用 A → C 的开发案例，以及 C 的模拟运行器。共享机器可读合同在 [contracts/case.schema.json](../../../contracts/case.schema.json)；模型和正式检索接入不属于此合同。

## 文件

- UTF-8，一行一个 JSON 对象；正常交付无 BOM、无空行。
- C 兼容文件开头 BOM 和空行，物理行号仍按原文件计算。
- 每行最多 1 MiB（不含 LF/CRLF 行结束符，文件头 BOM 计入该行）、文件最多 32 MiB，全部字段都计入。超限在检索前拒绝。
- 对象的键区分大小写；同一个对象内重复键拒绝。转义写法不同但解码后相同的键也算重复。

最小例子：

```json
{"case_id":"case-001","task_id":"task-001","split":"dev","condition_id":"no-history","current_request":"Find a skill for mesh analysis","history":[]}
```

字段类型、必需项、枚举和答案键由 Schema 定义；此外，必需文本不能全是 Unicode 空白，case_id 不能重复，同一 task_id 不能跨 dev/test。C 逐条检查并完成整批校验后才检索，不自动补值或跳过坏案例。

全空白检查采用 Go strings.TrimSpace 的 Unicode White_Space 集合：U+0009–000D、U+0020、U+0085、U+00A0、U+1680、U+2000–200A、U+2028–2029、U+202F、U+205F、U+3000。A 的实现按同一集合检查，不依赖各语言默认正则或 strip 的不同定义；检查不修改文本。

## 普通扩展字段

例如增加 `"source_note":"prepared by A"` 后应被接受、保留。顶层、history 消息及更深层的扩展均如此；值可以是字符串、数字、布尔、null、数组或对象。

保留是指接收后的案例数据再次序列化时字段和值仍在，不要求逐字节相同。
只读案例快照是本轮 Go 实现方式；调用者不能通过改快照字节来改变已校验数据。
这些字段不自动进入预测，也不会参与检索或模型输入。

## 答案字段

五个保留名称：skill_names、gt_skill_ids、core_gt_ids、relevance、answer。
Schema 的全树递归检查拒绝任何对象中的这些精确键名，包括未知元数据内的对象。
键经过 JSON 解码后比较，区分大小写；不检查字符串值中是否含某个单词。

这是一份明确名单，不保证能识别任意伪装过的答案。检索边界仍只能读取 current_request 和 topK。

## 拒绝与报错

必须保留“文件行号 + 字段路径/键名 + 原因”等可定位信息。以下是说明形式，不要求逐字一致：

- 第 2 行：current_request 缺失。
- 第 3 行：history[0].role 只能是 user 或 assistant。
- 第 3 行：metadata.relevance 是禁止字段。
- 第 4 行：对象键 source_note 重复。
- 案例 case-001：case_id 在文件中重复。

完整合法案例只增加一个禁止字段，也必须拒绝；不能仅靠其他字段缺失碰巧拒绝。
输入有问题时，不调用检索、不生成本次结果、不修改输入文件。

## 实现状态

当前本地 Go 输入层已执行共享 Schema，并通过完整快照保留普通扩展；往返、隔离与非法输入测试已通过，见 [验证记录](../validation-current.md)。
JSON Schema 负责校验，快照负责保留；两者分别有行为检查。文件故障、临时摘要发布、32 MiB 文件边界和完整回归也已通过。A 分支的 5 条案例可读，但双方案例 Schema 的扩展规则仍有差别，详见 [交接说明](../../../docs/C_HANDOFF.md)。
