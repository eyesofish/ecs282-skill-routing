# 技术决定：本地模拟实验运行器

日期：2026-11-14。依据 [spec.md](spec.md)；下文保留设计阶段的取舍与当时状态，不是当前执行状态。后续已完成输入层 Red/Green，最新结果见 [validation-current.md](validation-current.md)。

## D1：案例文件继续使用 JSONL，共享规则用 JSON Schema

**Decision**：本轮使用 UTF-8 JSONL；单案例的可执行合同为仓库根目录 `contracts/case.schema.json`，采用 JSON Schema Draft 2020-12。它是字段结构规则的唯一维护位置。正式输入来自 A，C 不清洗输入。

**Rationale**：A 与 C 可以直接查看案例；两种语言可以使用同一份 Schema 检查字段存在、类型、枚举、禁止的答案字段。接收方的校验库负责执行规则，不各写一份字段规则解释器。Schema 允许普通扩展字段；数据是否保留仍由接收代码保证。

**Alternatives considered**：只用 Go struct 会产生一份语言专属定义，也无法自动保留扩展字段。为案例文件改用 Protobuf 会增加生成工具和转换步骤，本轮不需要这些步骤来完成验收。

依据：[JSON Schema 对象与扩展字段](https://json-schema.org/understanding-json-schema/reference/object)。

## D2：用固定版本的校验库执行合同

**Decision**：实现阶段引入 `github.com/santhosh-tekuri/jsonschema/v6 v6.0.3`，固定到 go.mod/go.sum。该 tag 的 go.mod 声明 Go 1.21，本项目保持 Go 1.22 兼容目标，当前安装工具链为 1.27.4。

Schema 由未来的 `contracts/embed.go` 嵌入二进制，启动时注册并编译一次。注册资源后使用 `UseLoader(nil)` 禁止未注册 Schema 的后备加载；所有项目引用都使用同一文件内的 `$defs`。运行演示不需要网络。首次准备依赖时可以下载模块，此后可用已缓存依赖构建和测试。

**Rationale**：增加一个直接依赖，换取共享字段规则可执行；比在 Go 中重新手写 Schema 的子集更容易保持一致。需要将库的错误转换成“输入行号 + JSON 字段路径 + 原因”。

**Alternatives considered**：全标准库依赖更少，但仍需维护类型、必填、枚举等重复规则。这里选择执行共享合同；尚未修改依赖或下载模块。

核对来源：[v6.0.3 发布](https://github.com/santhosh-tekuri/jsonschema/releases/tag/v6.0.3)、[go.mod](https://raw.githubusercontent.com/santhosh-tekuri/jsonschema/v6.0.3/go.mod)、[Compiler API](https://raw.githubusercontent.com/santhosh-tekuri/jsonschema/v6.0.3/compiler.go)、[加载器](https://raw.githubusercontent.com/santhosh-tekuri/jsonschema/v6.0.3/loader.go)。

## D3：保存原始案例，业务读取明确的字段视图

**Decision**：每条 Case 保存一份复制后的 `json.RawMessage` 快照，以及按精确字段名提取的已知字段视图。Case 在本轮按只读数据使用；对外不暴露可修改的原始字节切片，不提供修改输入的 API。再次序列化同一 Case 使用原始快照。

顶层、history 消息内以及更深层的普通未知字段都保留。承诺字段和值不丢失，不承诺空格、字段顺序或转义写法相同。预测文件只记录已约定的结果字段，不复制原始案例或扩展字段。

Schema 校验输入用 `json.Number` 表示数字，原始快照负责输出时保持数值，不经 float64 往返。按键名精确投影已知字段，不能在校验后再把整个对象按 Go struct 的宽松大小写规则解码。

**Rationale**：只去掉 DisallowUnknownFields 会丢数据；只保存顶层 Extra 又可能丢掉历史消息里的扩展。快照适合本轮不修改案例的流程。保留原始字节前必须复制 Scanner 的缓冲区。

**Alternatives considered**：为 Case 和每条 Message 分别维护可修改字段与 Extra，再写合并编码器，需要解决两份数据冲突。本轮没有编辑案例的需求。

依据：[Go RawMessage 与 Decoder](https://pkg.go.dev/encoding/json)、[校验库的 UnmarshalJSON](https://raw.githubusercontent.com/santhosh-tekuri/jsonschema/v6.0.3/loader.go)。

## D4：未知字段兼容与答案隔离分别规定

**Decision**：合同保留五个禁止键名：`skill_names`、`gt_skill_ids`、`core_gt_ids`、`relevance`、`answer`。前四个来自数据及评估约定，answer 保留既有消息答案字段测试的语义。

共享 Schema 在案例、历史消息和普通扩展对象的各层检查这些键；未知数组中的对象也检查。名称按解码后的字符串精确匹配、区分大小写；不搜索普通字符串中的词语。其他大小写写法是未使用的扩展字段，不会覆盖已知字段。

Schema 的 noAnswerFields 从根递归遍历各类 JSON 值，应用同一禁止键规则；结构字段约束与该全树规则通过 allOf 组合。它不猜测未知文本是否含答案。真正的调用边界仍只传 current_request 与 topK，不能把整条 Case 送给检索器。

**Rationale**：放宽扩展字段不能顺带放开原有答案字段。让 A/C 的 Schema 校验执行相同规则，避免维护第二份 Go 禁止名单。

**Alternatives considered**：继续拒绝所有未知字段不符合新 Spec；仅在 Go 中检查禁止键会让 A 的 Schema 检查与 C 不一致。

## D5：解析与业务校验各自负责一层

**Decision**：完整流程为“字节大小/UTF-8 → 重复对象键检查 → Schema → 已知字段视图及非空白检查 → 跨案例规则”。

- JSON 对象键区分大小写；任何层级的重复键拒绝。扫描解码后的键名，因此 a 与对应 Unicode 转义形式视作相同键。
- Schema 检查必需字段的存在和类型。必需字符串/数组不能为 null；普通未知字段可以为 null。
- Schema 检查字符串长度至少为 1；Go 使用 strings.TrimSpace 检查全空白。A 的对应检查按 Go 文档列出的 Unicode 空白集合执行，不依赖语言默认正则的 \s 定义。
- Go 检查 case_id 文件内唯一、同一 task_id 不跨 dev/test。
- 每条物理行最多 1 MiB，整个文件最多 32 MiB，扩展字段也计入。
- 继续兼容仅文件开头的 UTF-8 BOM 和空行。这是本项目对 JSONL 的读取扩展；A 正常输出无 BOM、无空行、一行一条对象。

**Rationale**：对象转成 map 后无法发现重复键；普通 struct 解码会忽略字段名大小写。先检查再投影，可避免歧义。限额和整批预检保留现有运行边界。

依据：[JSON Lines 格式](https://jsonlines.org/)、[Go strings.TrimSpace](https://pkg.go.dev/strings#TrimSpace)、[Go JSON 解码规则](https://pkg.go.dev/encoding/json#Unmarshal)。

## D6：保留顺序运行与分层错误处理

**Decision**：全部输入通过后再独占创建结果目录；Retriever 仍只接收 context、query、topK。单条检索异常记录错误并继续；输入/配置错误不检索；取消或写盘失败停止并报告未完成。摘要最后发布，预测写入及关闭失败时不得留下可当成完成标记的摘要。

**Rationale**：复用当前编排、mock 与结果结构；新改动主要在输入层。已存在目录拒绝覆盖，不为本轮引入并发、断点续跑或重试框架。

**Alternatives considered**：边读边跑会在发现坏输入前产生部分实验；本轮继续整批检查。

## D7：Protobuf/gRPC 留给真实检索接入选型

**Decision**：本轮 mock 是 Go 进程内调用，不定义或实现网络服务、Python 启动器或 DeepSeek 客户端。候选选择记录如下，尚未替换已发布的同机 JSONL 管道提案。

| 候选 | 收益 | 新增责任 |
| --- | --- | --- |
| 子进程 + JSONL | 可直接查看消息，沿用当前接口草案 | 生命周期、消息边界、刷新、日志隔离、超时与取消 |
| Protobuf + 子进程 | 共用 .proto，生成消息类型 | 生成工具；二进制消息需明确分帧，仍需管理进程和错误 |
| gRPC + Protobuf | 生成客户端/服务端，已有 RPC 调用机制 | 本地监听地址、启动就绪、生命周期、状态码与 deadline 映射 |

真实接入时，C 负责包装 B 的 Python 检索函数。是否采用 gRPC 不改变 A 的文件格式，也不改变 DeepSeek 提供的 HTTP/JSON 接口。

依据：[gRPC 概念](https://grpc.io/docs/what-is-grpc/core-concepts/)、[Protobuf 消息分帧](https://protobuf.dev/programming-guides/techniques/#streaming)。

## 研究结论

本功能没有未解决的技术阻塞。后续检索传输协议属于另一个功能的设计决策。现有代码审查和依赖研究均为只读；未知字段测试尚未编写或运行，不能声称已观察到本次 TDD 的 Red/Green。

2026-11-14 设计验证：用当前环境的 Python jsonschema Draft202012Validator 检查 Schema 自身及 42 组合同样例，全部符合预期；包含三条现有开发案例、普通/嵌套/历史扩展、精度敏感数字、必需字段缺失/null、五个禁止答案键及转义键。Go 语义检查与 Schema 的分工单独核对，空白字符串仍需 Go 业务校验。代码、测试、go.mod 和历史 tasks/validation 文件的内容校验值未变；这些检查不代表 Go 新实现已通过。
