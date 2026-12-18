# FlowGuard

**为没有标准写入 API 的业务系统提供可验证的浏览器自动化。** 从人工示范生成参数化流程，通过独立数据源确认写入。提交后即使连接中断，同一业务编号也只会回读对账。

[查看实测结果](benchmarks/README.md) · [复算公开基准](benchmarks/reference/README.md) · [导入人工示范](docs/recording.md) · [接入业务系统与 MCP](docs/integration.md)

## 一次报销如何完成

示例使用虚构员工的差旅报销。浏览器查询员工、填写表单、预览并提交。即使页面显示“已批准”，执行器仍会检查独立数据库，确认只新增了一条预期记录，且原有记录保持不变。

```mermaid
flowchart LR
    A[人工示范] --> B[参数化草稿]
    B --> C[执行与局部修复]
    D[(已验证计划)] --> C
    C --> E{审批及身份一致}
    E -->|是| F[写入意图落盘]
    E -->|否| G[停止]
    F --> H[单次提交]
    H --> I{独立回读}
    J[恢复待定操作] --> I
    I -->|不确定或有差异| K[保留待对账状态]
    I -->|符合预期| L[签发凭证]
    L -->|本次有候选计划| D
```

| 执行环节 | 代码及约束 |
| --- | --- |
| 录制与编译 | [Recorder 导入](flowguard/trace.py) · [参数绑定](flowguard/compiler.py) · [执行器](flowguard/engine.py)。首次可在预审路径中调用模型选路，缓存命中时直接绑定新参数。 |
| 元素定位 | [Playwright 与 CDP](flowguard/browser.py) · [候选评分](flowguard/surgical_heal.py)。原定位失效时检查控件名称、角色与唯一性，默认每次最多修复两步。 |
| 写入与恢复 | [SQLite WAL 与租约](flowguard/ledger.py)。业务编号绑定请求摘要。持久化提交意图后即使进程退出，重启也不会自动重发。 |
| 回读与审计 | [差异检查](flowguard/engine.py) · [Ed25519 验签](flowguard/signing.py)。仅在确认后保存凭证和候选计划。 |
| Agent 集成 | [MCP 服务](flowguard/service.py)只暴露已注册的工作流和状态查询。审批签名绑定请求内容及过期时间。 |

## 直接看结果

**FlowGuard 本地实测**使用 Windows 无头 Edge 和 9 步模拟报销流程。8 个场景中，正常提交、页面改版、响应丢失均通过回读。其余 5 个错误结果全部检出。使用原编号再调用 8 次，新增记录为 0。每个场景只测一轮，未启用外部模型。[逐次记录](benchmarks/sample/report.json) · [签名凭证](benchmarks/sample/receipt.json) · [测试方法](benchmarks/README.md)

**公开研究对照**包含 364 条原始试验观测。下表展示历史数据复算值，FlowGuard 没有重跑这些外部系统或模型实验。

| 评测 | 基线 | 对照组 |
| --- | --- | --- |
| [OpenEMR 18 步留言](benchmarks/reference/openemr.csv) | Agent 中位数 70.4 秒，成功 10/10 | 回放 39.2 秒，按展示值降低 44.3%，模型调用 0 次，成功 19/20 |
| [丢失响应后最终仍有重复记录的任务](benchmarks/reference/lost_response.csv) | 8/32（25%） | 0/32 |
| [72 次错误写入中漏检的次数](benchmarks/reference/faults.csv) | 页面回显 54/72（75%） | 单一记录回读 9/72，完整回读 0/72 |

[基准说明](benchmarks/reference/README.md)列出了原始文件版本、样本量、裁判定义和取整差异。用 Python 3.11+ 在仓库根目录即可离线复算，无需安装依赖。

```sh
python benchmarks/reference/report.py
```

## 五次调用跑通演示

在 Python 3.11+ 虚拟环境中安装。所有示例仅操作本机临时网页和 `.flowguard/` 下的合成数据，CLI 演示自动批准当前请求。

```sh
python -m pip install -e ".[dev,mcp]"
python -m playwright install chromium

python -m flowguard demo --operation-id A01 --receipt A01.json
python -m flowguard demo --operation-id A02 --amount 35.00
python -m flowguard demo --operation-id A03 --drift
python -m flowguard demo --operation-id A04 --drift --fault lost
python -m flowguard demo --operation-id A04 --drift --fault lost
```

在空状态目录中，预期依次得到 `cold`、`warm`、`healed`、`reconciled`、`deduplicated`。最后一次直接返回第四次的凭证。若已安装 Edge，可在 PowerShell 设置 `$env:FLOWGUARD_CHANNEL="msedge"`，跳过下载 Chromium。

```sh
python -m flowguard verify A01.json --public-key .flowguard/receipt.pub
python -m flowguard status A04
python -m benchmarks.run
python -m pytest -q
```

要执行浏览器和 MCP 集成测试，先设置环境变量 `FLOWGUARD_BROWSER_TESTS=1`。可用 Docker 独立运行浏览器基准。

```sh
docker build -t flowguard .
docker run --rm --init --shm-size=1g flowguard
```

## 接入范围

当前实现面向**单机、单次提交、只新增一条记录**的工作流。人工审核要确认准备步骤没有写入副作用。不同应用可各自注册工作流，跨系统的多次提交需要拆分业务编号并设计补偿。系统不会自动撤销错写，也无法检测回读范围之外的变更。状态目录含私钥、操作标识和待对账快照，需限制访问并持久保存。

[MIT 许可](LICENSE) · [代码署名与研究来源](NOTICE.md)
