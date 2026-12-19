# 响应丢失与迟到提交

在仓库根目录安装项目后运行。仅需 Python 与本地回环网络，输出目录必须为空或尚未创建，且位于仓库之外。

```sh
python -m benchmarks.lost_response --out ../local-results/lost_response
python -m benchmarks.lost_response.check ../local-results/lost_response/report.json
```

[任务输入](tasks.json)沿用 [Richard Abrich 的 E2 实验](https://arxiv.org/abs/2611.39728v3) 中的 32 个业务编号、应用分组、合成内容和延迟分配。各应用名仅表示任务来源。输入由固定版本的 [make_schedule](https://api.github.com/repositories/1135998197/contents/docs/eval_results/commitjit_v3/live_harness/r3_core.py?ref=360276d8c5ee4dc1820aac0a1835e4fce30dd739) 和 [delay_schedule](https://api.github.com/repositories/1135998197/contents/docs/eval_results/commitjit_v3/ledgers/regime3_e2_dropped_ack_results.json?ref=360276d8c5ee4dc1820aac0a1835e4fce30dd739) 生成。参阅[原始研究代码许可](https://api.github.com/repositories/1135998197/contents/LICENSE?ref=360276d8c5ee4dc1820aac0a1835e4fce30dd739)。运行器使用本地任务文件并校验其摘要。第二条命令核对任务配对、延迟下限及汇总计数，校验失败会返回非零退出码。

## 实验方法

- 各任务在脚本对照组和 FlowGuard 组各运行一次。各组的请求按业务编号隔离，并发执行。临时 HTTP 服务在收到请求后按任务设定等待 0、3、10 或 45 秒，再将业务记录写入 SQLite。服务端没有唯一约束，所有提交均在 30 秒后向客户端返回 HTTP 502。等待使用实际墙钟时间。
- 对照组遇到 502 后独立查询，未见记录时重发一次。FlowGuard 组通过 `Engine.run` 执行相同请求。首次调用仍待对账时，重新打开持久化操作日志，用原业务编号再调用一次。每次调用最多回读三次，间隔 100 毫秒。
- 客户端结束后，裁判等待 120 秒，再通过新 SQLite 连接按组和完整业务编号统计最终持久化条数。客户端在结束时的确认状态仍按原值保留，不会用裁判的后见信息补记成功。
- 输出 `report.json`，包含逐条记录、各组和延迟分桶。重复任务率为 `duplicates / tasks`。已确认且最终恰好一条为 `verified`，错误宣称完成为 `false_success`，最终恰好一条但系统未确认的为 `unconfirmed_single`。行内 `commit_s` 和 `http_502_s` 分别是各次请求从发起至落库、收到错误响应的耗时。

## 可比范围

本实验考察既定重试策略与持久化提交保护，复用 E2 的任务和故障时序。执行端为本地 HTTP 适配器，应用由隔离的合成服务代替，裁判使用数据库。原论文使用真实四应用、模型决策与独立浏览器裁判。两者的执行策略、对账时序与判定通道不同，不能将本脚本的组间差值外推到模型或生产系统。
