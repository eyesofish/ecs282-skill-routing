# 数据结构与状态

日期：2026-11-14。设计目标，尚未全部实现。单案例字段规则以 [共享 Schema](../../contracts/case.schema.json) 为准。

## Case：只读的输入案例

| 字段 | 规则 | 用途 |
| --- | --- | --- |
| case_id | 必需、非空白字符串，文件内唯一 | 关联预测与历史条件实例 |
| task_id | 必需、非空白字符串；同任务不能跨 dev/test | 关联原始任务 |
| split | 必需，dev 或 test | 表明实验划分 |
| condition_id | 必需、非空白字符串 | 标识历史条件，不解析 case_id 来猜 |
| current_request | 必需、非空白字符串，正文不修改 | 本轮唯一的检索文本 |
| history | 必需数组，允许 []，不接受缺失或 null | 本轮保留但不进入检索 |
| 其他普通字段 | 接受并保留 | 扩展元数据，不影响当前业务 |

Case 由两部分组成：已知字段的只读视图，以及整条案例的 json.RawMessage 快照。
快照复制输入缓冲区，访问时不返回可被外部修改的共享切片。本轮不提供修改输入的功能，避免已知字段与快照出现两份不同值。

再次序列化同一案例时使用快照。保留字段与 JSON 值，包括嵌套结构、大整数和未知 null；不保证空格、键顺序和转义写法完全一样。不把快照或扩展字段自动写入 Prediction。

## Message：history 中的一条消息

| 字段 | 规则 |
| --- | --- |
| role | 必需，user 或 assistant |
| content | 必需、非空白字符串 |
| 其他普通字段 | 作为案例快照的一部分保留 |

本轮不因 history 有内容而改用历史检索。对 history 的检查用于保证输入合同一致。

## 校验层次

1. 编码与边界：UTF-8、每条物理行不超过 1 MiB、文件不超过 32 MiB；单行一个对象；兼容文件头 BOM 和空行。
2. 对象结构：重复 JSON 键拒绝，按解码后的键名判断；已知字段精确匹配大小写。
3. Schema：必需字段、类型、枚举、长度至少为 1；禁止答案键在全 JSON 对象树内检查。
4. 业务：非空白、case_id 唯一、同一 task_id 不跨 split。字符串校验不修改原文。

禁止键为 skill_names、gt_skill_ids、core_gt_ids、relevance、answer，区分大小写。
它们也不能藏在普通扩展对象或未知数组中的对象里。普通字符串内容不做关键词扫描；
这些键的不同大小写作为未知字段保留，但不会覆盖已知字段，也不进入业务输入。

例：同时有 current_request 与 CURRENT_REQUEST 时，业务只读取前者，后者保留为扩展；只有 CURRENT_REQUEST 时，仍因缺少 current_request 而失败。

## Prediction：每条案例的一条输出

保留现有 schema_version=1。共同字段：
run_id、case_id、task_id、condition_id、strategy=query_only、method=mock、simulated=true、status。

- 成功：status=ok，ranked_skill_ids 是有序、非空、无重复的 demo ID，长度不超过 top_k。
- 失败：status=error，error 包含 code、message；不携带成功排名。
- 输出顺序与案例顺序相同；错误也占一条记录。
- 不自动附带 current_request、history、原始快照或未知元数据。

mock 池为 demo/alpha、demo/beta、demo/gamma；正常返回前 min(top_k,3) 项。这不是正式候选库，不计算检索指标。

## RunConfig：本次运行摘要

保持现有输出字段：schema_version、run_id、strategy、method、simulated、top_k、
mock_fail_on_call、input_file、input_sha256、go_version、code_revision、
code_dirty（无法确定时为 null）、started_at、finished_at、status、total、succeeded、failed。
已存在的 mock 版本/池说明继续保留，不把新增字段兼容规则误当作换模型版本。

input_sha256 对原始输入文件字节计算，包括普通扩展字段；加入备注可能改变输入校验值，
但不能改变传给检索器的 query。时间统一使用 UTC。

## 状态

输入或参数不合格 → 不创建本次结果目录，不调用检索。
全部输入通过 → 独占创建目录 → 顺序检索 → 写入并关闭预测 → 最后发布摘要。

- completed：全部成功，退出 0。
- completed_with_errors：全部处理完且存在单条失败，退出 1。
- 未完成：取消或文件失败；没有有效完成摘要，退出非零，已有部分文件保留。

错误应包含可用的物理行号、案例编号或字段路径；不要只返回“数据错误”。
文件语法尚无法解出 case_id 时，行号和解析原因即可。