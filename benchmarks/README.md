# 本地评测

在仓库根目录运行。请为每次评测指定仓库外的新目录。命令行会拒绝覆盖旧报告，也会拒绝写入当前工作树。浏览器演示只使用合成数据。GitHub 工作流仅检查静态规则、打包和镜像构建。

| 任务 | 输入 | 评测方法 |
| --- | --- | --- |
| [留言工作流](openemr/README.md) | [任务清单](openemr/tasks.csv) | 比较冷选路与已验证计划回放，通过独立数据库和已保存行 OCR 判定 |
| [响应丢失与迟到提交](lost_response/README.md) | [配对任务](lost_response/tasks.json) | 按原任务的延迟分配注入 HTTP 故障，独立统计最终重复记录和客户端确认 |
| [持久化故障](effect/README.md) | [场景定义](effect/scenarios.json) | 复用固定版本的写入服务和独立数据库裁判，比较页面信号、REST 及双表读取 |
| [差旅报销](run.py) | [表单与合成故障](../flowguard/demo.py) | 逐步验证浏览器执行、局部修复、重复调用和凭证签名 |

## 快速运行

安装步骤见[仓库首页](../README.md)。示例中的 `../local-results` 与项目目录同级。

```sh
python -m benchmarks.run --out ../local-results/expense
python -m flowguard verify ../local-results/expense/receipt.json --public-key ../local-results/expense/receipt.pub
python -m benchmarks.lost_response --out ../local-results/lost
python -m benchmarks.lost_response.check ../local-results/lost/report.json
```

留言和持久化故障测试需要固定版本的外部评测组件。请按各目录说明使用隔离环境，首次下载会校验来源文件的 SHA-256。可传入本机已校验的源码目录离线运行。不要使用真实患者或公司的业务数据。

## 报销测试的判定规则

每轮从正常提交开始，随后改变控件 ID、断开提交响应、修改员工、修改金额、重复写入、增加无关记录、模拟未落库。可传入 `--rounds 3` 重复运行。每次重复请求均沿用原始业务编号。

执行器对照主键和行摘要，独立裁判按插入顺序检查原表前缀与新增行。计时从调用执行器开始，到返回结果结束，排除浏览器启动与第二次请求。此场景默认禁用模型，仅验证执行和恢复逻辑。

- `report.json` 记录每次调用的判定、修复和重复请求信息。`missed` 是错误被报告为成功的次数，`false_alarms` 是正确结果被拒绝的次数。
- `receipt.json` 与 `receipt.pub` 用于复核首笔正常请求的签名。测试使用临时私钥。正式审计需通过可信渠道固定公钥。
- 当注入与预期不符、重复调用改写记录、签名无效或裁判发现误判时，运行器以非零状态退出。
