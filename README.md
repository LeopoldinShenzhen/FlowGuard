# FlowGuard

为没有标准写入 API 的业务系统提供可验证的浏览器自动化。从人工示范生成参数化流程，提交前核对审批和对象身份，提交后从独立数据源确认业务结果。

[录制工作流](docs/recording.md) · [接入应用与 MCP](docs/integration.md) · [运行本地评测](benchmarks/README.md)

## 为什么要独立回读

差旅报销页面可能已显示“批准”，实际写入的金额却有误。也可能数据库已经提交，浏览器只收到超时。FlowGuard 在提交前记录业务编号、请求指纹和原有行的摘要。无论页面如何响应，只有独立回读发现恰好新增一条符合预期的记录，并且原有记录均未改变，执行器才会签发凭证。

```mermaid
flowchart TD
    A[示范草稿或已验证计划] --> B[审批与参数绑定]
    B --> C[准备表单并局部修复定位]
    C --> D{身份和授权有效}
    D -->|否| E[停止]
    D -->|是| F[持久化写入意图]
    F --> G[提交一次]
    G --> H{独立回读}
    J[恢复待定操作] --> H
    H -->|不确定或有差异| K[保留待对账状态]
    H -->|符合预期| L[签发凭证]
    L -->|有候选计划| M[更新计划缓存]
```

## 核心模块

| 模块 | 行为 |
| --- | --- |
| [示范导入](flowguard/trace.py)与[编译](flowguard/compiler.py) | 导入经审核的 Chrome Recorder 操作，将示例值绑定为参数。缓存计划签名覆盖流程作用域与步骤。 |
| [可选模型选路](flowguard/planner.py) | 首次执行可从预审路径中选择一条。缓存命中后直接绑定参数并回放。 |
| [浏览器驱动](flowguard/browser.py)与[定位修复](flowguard/surgical_heal.py) | 通过 Playwright 或 CDP 操作页面。结合无障碍名称、控件角色和唯一性判断候选，遇到歧义停止。 |
| [操作日志](flowguard/ledger.py)与[执行器](flowguard/engine.py) | SQLite WAL、互斥租约与递增令牌约束写入。操作进入待对账状态后，同一编号只允许回读。 |
| [审批与凭证](flowguard/signing.py) | 通过 Ed25519 验证审批授权、缓存计划和执行凭证。 |
| [MCP 工具](flowguard/service.py) | 向 Agent 暴露预注册工作流及状态查询。审批私钥由独立签发者保管。 |

## 本机演示

使用 Python 3.11+ 虚拟环境，在仓库根目录执行。演示应用仅在回环地址运行，使用虚构员工与本机 SQLite 数据库，命令行演示自动批准本次合成请求。

```sh
python -m pip install -e ".[dev,mcp]"
python -m playwright install chromium
python -m flowguard demo --operation-id A01 --receipt .flowguard/A01.json
python -m flowguard demo --operation-id A02 --amount 35.00
python -m flowguard demo --operation-id A03 --drift
python -m flowguard demo --operation-id A04 --drift --fault lost
python -m flowguard demo --operation-id A04 --drift --fault lost
python -m flowguard verify .flowguard/A01.json --public-key .flowguard/receipt.pub
python -m flowguard status A04
```

请使用新的状态目录和业务编号开始演示。前两笔演示编译与回放，第三笔更改金额控件，最后两次用同一编号演示断连对账和去重。已安装 Edge 时可在 PowerShell 中设置 `$env:FLOWGUARD_CHANNEL="msedge"` 并跳过浏览器下载。

## 测试与 Docker

```sh
python -m pytest -q
python -m benchmarks.run --out ../local-results/expense
docker build -t flowguard .
docker run --rm --init --shm-size=1g -v flowguard-local:/reports flowguard
```

设置 `FLOWGUARD_BROWSER_TESTS=1` 可启用浏览器和 MCP 集成测试。Docker 将评测文件写到本机卷，重复运行时请换用新卷或在镜像名后指定新的输出路径，例如 `python -m benchmarks.run --out /reports/another-run`。各评测的输入、依赖与判定方法见[评测指南](benchmarks/README.md)。

## 适用边界

当前工作流以单机、单次提交、单条新增为边界。准备步骤须经人工审核，不能触发业务写入。多次写入应拆分业务编号，并为跨系统操作设计补偿。回读只能发现所选视图覆盖的变化，不能自动撤销错误写入。状态目录包含签名密钥、操作编号和摘要，请限制访问并持久保存。

[MIT 许可](LICENSE) · [代码署名与数据来源](NOTICE.md)
