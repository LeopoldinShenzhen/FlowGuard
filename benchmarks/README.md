# 评测与复现

| 想看什么 | 直接查看 | 从仓库根目录运行 |
| --- | --- | --- |
| 已发表实验的逐条数值与口径 | [364 行公开数据](reference/README.md) | `python benchmarks/reference/report.py` |
| 本地浏览器实际运行的每次写入和判定 | [8 项结果](sample/report.json) | `python -m benchmarks.run` |
| 本地正常提交的 Ed25519 凭证 | [凭证](sample/receipt.json) · [公钥](sample/receipt.pub) | `python -m flowguard verify benchmarks/sample/receipt.json --public-key benchmarks/sample/receipt.pub` |

## 本地工作负载

[运行器](run.py) 启动临时 HTTP 应用和独立浏览器，录入虚构员工的差旅报销，再从新的 SQLite 连接读取整张报销表。每轮按 [audit.py](audit.py) 的调度顺序跑 8 次。第二次使用相同业务编号调用，断言所有行保持不变。正常写入还要求重复调用返回相同凭证。裁判按原始行顺序检查新增行和原表前缀，执行器按主键集合比较。

| 场景 | 注入行为 | 样例运行结果 |
| --- | --- | --- |
| clean | 无 | 新增一行，签发凭证并缓存 |
| drift | 金额输入框 ID 变化 | 修复 1 个定位器，验证后保存 |
| lost | 数据提交后断开 HTTP 连接 | 回读确认，重复请求返回同一凭证 |
| wrong_target、wrong_amount | 服务端悄悄修改员工或金额 | 2 次字段不一致 |
| duplicate、extra | 重复写入或额外写入另一笔业务 | 2 次存在多余记录 |
| missing | 页面显示成功，实际未写入 | 限次回读后仍无新增记录 |

本次使用 Windows、Python 3.13、Playwright 1.66 和无头 Edge。每个场景仅执行一轮，5 个错误结果全部检出。8 个重复请求额外写入 0 条。耗时从调用执行器开始，到收到结果为止，排除启动浏览器和二次调用。此样例禁用规划器，不能用它估算模型节省的时间或费用。

## 自行运行

先按[安装说明](../README.md)准备浏览器。在仓库根目录执行下列命令可重复三轮。默认一轮，报告目录默认为 `.flowguard/benchmark`。指定输出目录时，请选择空目录，以免覆盖此前生成的同名报告。

```sh
python -m benchmarks.run --rounds 3 --out .flowguard/three-rounds
python -m flowguard verify .flowguard/three-rounds/receipt.json --public-key .flowguard/three-rounds/receipt.pub
```

`report.json` 的 `totals.missed` 是错误写入被当作成功的次数，`false_alarms` 是正确写入被判失败的次数。注入未生效、重复调用改写数据、凭证不匹配或判定出错均会导致命令失败。临时签名私钥和业务数据库在测试结束后清理。随附公钥便于检验文件是否匹配，真实审计须通过独立可信渠道固定公钥。
