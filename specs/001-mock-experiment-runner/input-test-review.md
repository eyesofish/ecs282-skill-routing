# 用三个问题检查 LoadCases

范围：`LoadCases(io.Reader) ([]Case, error)`，以及它返回的 Case 的只读访问和 JSON 往返。
代码见 [cases.go](../../internal/runner/cases.go)，测试见 [cases_test.go](../../internal/runner/cases_test.go)。

本页记录输入层轮次（T003～T009）：先观察 Red，再实现到 Green，当时完整套件的 25 个顶层测试与 111 个子测试通过。最新套件结果见 [validation-current.md](validation-current.md)，输出故障轮次见 [output-test-review.md](output-test-review.md)。

## 1. Contract：它向调用方承诺什么？

| 承诺 | 怎么检查 | 对应测试 |
| --- | --- | --- |
| 合法案例，包括普通扩展，能读取并完整往返 | 加一个备注；再换成空字符串/null/布尔/大整数/数组/对象；读回后比较 JSON 值 | TestCasePreservesUnknownFieldRoundTrip、TestCasePreservesExtensionValues |
| history 里的扩展也保留 | 使用带嵌套历史消息的样例，比较整条案例；修改返回的消息副本不改变案例 | TestCasePreservesNestedHistoryExtensions |
| 所有案例合法才返回整批结果 | 第二条坏输入、重复 case_id、同 task 跨 split，检查 error 且 cases 为 nil | TestLoadCasesRejectsWholeBatch |
| 读取故障明确上报 | Reader 在读前、半条 JSON、完整行及末行无换行时返回故障；检查 errors.Is 和无部分案例 | TestLoadCasesPropagatesReadFailure |

成功意味着输入通过当前合同，不意味着查到了正确 skill。LoadCases 不调用检索、不写结果文件；32 MiB 文件上限由 CLI 负责。

## 2. Invariant：变化后哪些性质仍然成立？

“任意变化”不意味着“任意输入都接受”。以下保留性质适用于变化后仍符合合同与大小限制的输入。

| 允许的变化 | 保持不变的性质 | 对应测试 |
| --- | --- | --- |
| 增加备注、history 或大写扩展 CURRENT_REQUEST；调整字段顺序、格式空格 | 真正的 current_request 正文不变，连两侧空格也保留；检索只收到该正文与 topK | TestCaseExactKeysAndRequestIsolation |
| 从第 1 行继续读到后面的长行 | 案例数量与顺序不变，前面案例的内容不被复用缓冲区覆盖 | TestCasesOwnTheirSnapshots |
| 调用方修改输入缓冲区、序列化结果或取到的 history 副本 | 已校验的 Case 不变 | TestCasesOwnTheirSnapshots、TestCasePreservesNestedHistoryExtensions |
| JSON 读入再编码 | 普通扩展的字段和值不变，大整数不能变成近似值；不要求空格和键顺序相同 | TestCasePreservesExtensionValues、TestCasePreservesNestedHistoryExtensions |

不变量也可以是失败时的约束：无论错误出现在哪一条，LoadCases 都不把前面读到的部分作为成功结果返回。

## 3. Failure Mode：它可能怎样违背承诺？

| 失败方式 | 挑战它的输入 | 对应测试 |
| --- | --- | --- |
| 合法扩展被拒绝，或接受后被丢弃 | 原案例只加一个备注；读取并重新编码 | TestCasePreservesUnknownFieldRoundTrip |
| 必需字段缺失/null/错误类型/全空白被接受 | 每次从合法案例只改一处；history 消息同样检查 | TestLoadCasesEnforcesRequiredFields、TestLoadCasesEnforcesHistoryFields |
| 字段名大小写混淆 | 只有大写必需键应拒绝；大小写并存时只读精确的小写键 | 上面两个字段测试、TestCaseExactKeysAndRequestIsolation |
| 重复键悄悄覆盖前值 | 根、history、嵌套对象/数组，以及转义后相同的键 | TestLoadCasesRejectsDuplicateJSONKeys |
| 放宽扩展时让已知答案字段进入案例 | 五个禁止键各放到根/history/嵌套对象/数组；字符串中含同名单词则应允许 | TestLoadCasesRejectsAnswerKeysThroughoutTree |
| 坏编码、坏 JSON、后半批失败被当作完整成功 | 合法第 1 条 + 非法第 2 条，检查物理行号和无部分结果 | TestLoadCasesRejectsWholeBatch |
| 行长度边界算错 | 1 MiB−1、1 MiB、1 MiB＋1，分别搭配 EOF/LF/CRLF | TestLoadCasesLineSizeBoundary |
| 读取异常被忽略 | 可控故障 Reader；正常分块 Reader 作为对照 | TestLoadCasesPropagatesReadFailure |

## 实际发现和修正

补测试后，旧实现实际暴露：拒绝普通备注、接受只有大写的必需字段、忽略重复键，以及嵌套错误无法准确定位到禁止键。已有的整批拒绝、行边界和读取故障测试直接通过，作为回归保留，没有故意制造失败。

实现现在先检查重复键，再执行嵌入的共享 Schema；按精确键名生成只读视图，复制完整 JSON 快照。Run 读取 Case 的访问方法；旧测试通过 LoadCases 构造案例，保留原有行为断言。

最后补了一个具体故障组合：Reader 返回“半条 JSON + 读取错误”。测试实际发现旧流程先解析半条 JSON，会掩盖原始读取原因。修复为先检查 Scanner 已收到的读取错误，再解析记录；该案例重新通过，完整回归也通过。

## 本轮边界和下一步

已完成 tasks 的 T003～T009 输入与正常运行部分。由于正向和负向测试挑战同一个 LoadCases，本轮先一起写出可运行测试并记录 Red，再实现、回归；不是先写完实现后倒推测试。

CLI 的三条带扩展案例检查了输出顺序、模拟标记、排名数量、摘要、输入 SHA256 和 UTC 时间；旧答案字段 CLI 测试已改为完整合法案例只加一个禁止字段。

后续进展：T010/T011 的文件创建、写入、关闭、摘要发布故障也已完成；摘要现在通过临时文件发布。T012～T016 的完整异常回归、验收和交付仍待完成。

继续学习时，先看 TestCasePreservesUnknownFieldRoundTrip 的输入、断言和对应实现，再看 TestLoadCasesRejectsDuplicateJSONKeys，观察同一个函数如何同时兑现“接受合法输入”和“拒绝有歧义输入”两项承诺。
