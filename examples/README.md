# 这三条样例是什么

cases.dev.jsonl 来自 SkillRouter Eval Core 的前三条真实任务：
3d-scan-calc、adaptive-cruise-control、azure-bgp-oscillation-route-leak。

保留原始英文 instruction_text 作为 current_request。只提取任务 ID 和请求正文，
自行添加 case_id、split=dev、condition_id=no-history、history=[]。
原始 skill_names、num_skills、tags 和答案文件均未进入样例。
这里的 dev 表示我们已经读过的开发材料，不是上游提供的正式划分。

来源：[SkillRouter Eval Core](https://huggingface.co/datasets/pipizhao/SkillRouter-Eval-Core)。
上游归属：任务源自 [SkillsBench](https://github.com/benchflow-ai/skillsbench)，
发布与评估整理见 [SkillRouter](https://github.com/zhengyanzhao1997/SkillRouter)。
使用数据需保留这些来源并遵守上游适用许可。

本次调研观察到 revision：20a03920e7f08d76b67af367350d25ef4468198e。
原始 tasks.jsonl 是通过 main URL 下载；文件 SHA256 为
760b9d5b345b929ded9eb14e8ef2fd61422a1fb63b6607facaed4fc3baf2634e。
正式数据获取由 A 固定 revision、划分与处理脚本；此处不声称已建立正式实验集。

模拟检索器始终返回 demo/alpha、demo/beta、demo/gamma 中的前若干项。
这些是假候选 ID，不属于正式候选库，也不是这三条任务的正确答案。
该演示不能用于计算 Hit/MRR/nDCG 或任何真实检索指标。
