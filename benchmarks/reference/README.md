# 公开基准的 364 条试验记录

这些数据来自 Richard Abrich 和合作者公开的三项实验，用于核对研究中的指标。FlowGuard 在这里重算历史数据，未执行原始网页操作。下面的数字不能当作当前版本的性能承诺。

| 实验 | 试验记录 | 基线 | 对照 |
| --- | ---: | --- | --- |
| [OpenEMR 18 步留言](openemr.csv) | 30 | Agent 中位耗时 70.4 秒，成功 10/10 | 编译回放 39.2 秒，成功 19/20，模型调用合计 0 次 |
| [响应丢失 E2](lost_response.csv) | 64 | 最终仍有重复记录的任务 8/32 | 租约与有限回读组 0/32 |
| [写入故障注入](faults.csv) | 270 | 页面成功信号漏检 54/72 | 单一记录回读漏检 9/72，完整回读漏检 0/72 |

## 复算

在仓库根目录用 Python 3.11+ 运行。两个命令都只使用标准库，无需模型密钥或业务账号。

```sh
# 离线校验 CSV 摘要并计算指标，输出 JSON
python benchmarks/reference/report.py

# 从 GitHub 读取三个固定版本的结果文件，校验 SHA-256 并逐行比对
python benchmarks/reference/report.py --verify-source
```

如需重新提取 CSV，运行 `python benchmarks/reference/extract.py`。脚本会在当前目录新建 `reference-extract/` 并保留仓库样本。若该目录已存在，脚本会停止以免覆盖。

## 指标口径

**OpenEMR** 使用公开演示实例和虚拟患者。两组都依赖屏幕输入，成功标准是消息出现在已保存行。耗时统计包含失败试验。以表中的一位小数计算，降幅为 `1 − 39.2 / 70.4 ≈ 44.3%`。从原始行计算，中位数约为 39.171 和 70.446 秒，降幅为 44.4%。第 20 次编译回放只填了表单，按修正后的判据计为失败。两组样本量不同，单个工作流的结果无法证明可靠性提升。

**响应丢失** 取自 [《Screenshots Are Not State》v3 的 E2 实验](https://arxiv.org/abs/2611.39728v3)。Claude Sonnet 在 Gitea、Mealie、Vikunja 和 Memos 上执行配对任务，代理按 0、3、10 或 45 秒延迟转发保存请求。独立会话最终找到同一标识的多条记录时，计为一个重复任务。基线组曾发生重复保存的另两例在最终检查前已由 Agent 清理。对照组的 32 件任务中有 31 件获得确认，另 1 件只由外部裁判确认恰有一条记录。

**故障注入** 的分母有两种。每组有 10 个场景，每个场景重复 9 次。独立 SQLite 裁判在其中 72 次发现错误结果。漏检率只在这 72 次中统计系统仍报告成功的比例，依次是 75%、12.5%、0%。若按全部 90 次试验统计，则是 60%、10%、0%。页面组读取模拟页面的成功信号，未使用实时视觉模型。单一记录回读漏掉了附带的账单变更。完整回读覆盖了实验涉及的所有可变表，检测到错误仍需后续处理。

## 数据来源

下列 GitHub API 链接固定到生成本目录数据时使用的提交。浏览器可在返回的元数据中查看 `html_url` 与 `download_url`。原始结果文件及许可由各发布者维护。

| 数据 | 公开结果文件 | 提取字段 |
| --- | --- | --- |
| OpenEMR | [2026 年 7 月的工作流计时记录](https://api.github.com/repositories/627024850/contents/packages/flow/benchmark/openemr/results.json?ref=22e2b3f18810ba74510e77fd57e8f80ad0593e6d) | 组别、序号、墙钟时间、成功标记、动作数、API 调用数 |
| 响应丢失 | [论文 v3 附件中的逐任务记录](https://api.github.com/repositories/1135998197/contents/docs/eval_results/commitjit_v3/ledgers/regime3_e2_dropped_ack_results.json?ref=360276d8c5ee4dc1820aac0a1835e4fce30dd739) | 组别、种子、应用、延迟、最终记录数、保存请求数、完成标记 |
| 故障注入 | [端到端持久化效果评估](https://api.github.com/repositories/627024850/contents/packages/flow/benchmark/effect_e2e/results.json?ref=22e2b3f18810ba74510e77fd57e8f80ad0593e6d) | 组别、场景、序号、裁判结果、系统成功标记 |

[提取脚本](extract.py) 仅保留实验分组键和数值观测，布尔值转为 0 或 1。[统计脚本](report.py) 从这些行独立计算指标。两脚本均为本项目编写。
