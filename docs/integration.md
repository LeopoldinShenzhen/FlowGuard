# 业务系统接入指南

## 定义写入边界

一个工作流只授权一个末尾 `submit`。所有其他步骤必须经审核且不改变业务数据。遇到自动保存、输入即提交或多次确认的系统，先重新划分流程并验证边界。操作编号应来自稳定的业务键，重试时沿用原值。编号在一个状态目录内全局唯一。

[人工示范导入](recording.md)介绍了如何从 Recorder 文件生成 `steps`。固定工作流名和作用域，例如 `Workflow("travel_expense", "tenant-a:finance-v2", steps)`。更换站点、租户或读取规则时更新作用域。审批覆盖名称、作用域、所有可选路线和本次参数。引擎信任调用方传入的浏览器和回读适配器，作用域字符串本身不会验证站点。

### 浏览器与回读

下面的函数适合接在业务系统适配器中。部署方提供可信的登录会话、只读查询及审批回调。CDP 地址仅限受信任的隔离浏览器。省略 `cdp_url` 时 Playwright 会启动新的浏览器。

```python
from flowguard import Engine
from flowguard.browser import Browser, browser_page


def submit_expense(state, spec, params, read_rows, authorize, base_url, cdp_url=None):
    with browser_page(cdp_url=cdp_url) as page:
        driver = Browser(
            page,
            base_url=base_url,
            identity_selector="[data-employee-id]",
            success_selector="[data-committed]",
            max_repairs=2,
        )
        return Engine(state).run(spec, params, driver, read_rows, authorize=authorize)
```

- `params` 为字符串字典。至少包含 `target` 和 `operation_id`。模板仅允许在 `fill`、`select` 的值中使用变量。登录口令不属于业务字段。
- `identity_selector` 应读取业务系统查询后展示的实际目标身份。不要指向刚填入的输入框。
- `read_rows()` 应经独立连接读取同一业务范围的完整快照。每行提供唯一字符串 `id`，其余列与全部业务参数精确对应。先将金额、编码等规范成统一格式。服务端生成的附加列、触发器副作用和关联表均需在建模时考虑。示例只覆盖报销表。
- `authorize(fingerprint)` 只能在授权有效时返回布尔值 `True`。准备和提交前可能多次检查，回调应能重复调用。生产环境可使用独立审批方签名和 `approved_by` 校验。
- 同一编号仅允许一个租约持有者。不同编号的并发写入若落入同一回读范围，可能被判为额外变更。使用隔离视图或串行调度。租约和本地 SQLite 无法在不同主机之间自动协调。

### 使用模型选择预审路径

为同一业务动作提供多条等价路径时，可在 `Workflow(..., alternatives={"compact": compact_steps})` 中登记其他模板。下面的规划器只收到流程名称、路线名称和步骤标签。请确认标签不含敏感内容。默认不调用外部服务。

```python
from flowguard.planner import ChatPlanner

planner = ChatPlanner("https://model.example/v1/chat/completions", "your-model")
result = engine.run(spec, params, driver, read_rows, authorize=authorize, planner=planner)
```

以 `FLOWGUARD_MODEL_KEY` 提供可选令牌。首次选择只接受已登记的路线名。模型无法下发任意浏览器操作。已验证计划命中时跳过选路，定位失效使用 DOM 修复。调整路线定义会改变缓存键。

## MCP 审批和调用

安装 `.[mcp]` 后，以下示例在本机使用虚构数据。实际部署时让审批者保管私钥，客户端只转交签名，服务端预置可信公钥。审批私钥和运行时凭证私钥必须分离。

```sh
python -m flowguard approve --key .flowguard/operator.key --operation-id M01
python -m flowguard serve --approver .flowguard/operator.pub
```

第一条命令首次生成密钥对，并将有效期 300 秒的审批 JSON 输出到终端。第二条展示 MCP 客户端应启动的 stdio 命令。配置客户端时使用可访问该环境的 Python 绝对路径和公钥绝对路径。独立进程需要共用同一个持久化状态目录，可在 `serve` 前加 `--state /path/to/state`。

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `expense` | `params` 传下方对象，`approval` 传第一条命令返回的完整对象 | `status`、执行模式和验证通过后的签名凭证 |
| `operation_status` | `operation_id` 传 `M01` | 当前状态及是否有有效租约 |

```json
{"operation_id":"M01","target":"E-017","amount":"19.50","memo":"Rail ticket"}
```

参阅[真实 stdio 客户端测试](../tests/test_service.py)以及[工具注册代码](../flowguard/service.py)。可按 `expense_tool` 的方式为每个系统注册独立的 `Tool`。服务端只接受受信任的预注册工作流，模型不持有审批私钥。命令行演示和 MCP 示例共享默认状态，生产系统请隔离演示环境。

## 出现超时怎么办

| 状态 | 后续动作 |
| --- | --- |
| `ready` | 提交意图尚未落盘。检查审批和目标，待租约释放后可使用原编号和原参数再次调用。 |
| `pending` | 已持久化写入意图。重启后同一请求只执行回读。即使在落盘后、点击前断电，也不会自动再次点击。 |
| `verified` | 再次调用核验历史签名并返回原凭证，不会重新提交或确认后续外部修改。 |

默认每次最多回读 3 次，间隔 100 毫秒。空结果或读取失败时允许等待。发现字段不符、旧记录改变或多余写入时立即返回 `pending`。CLI 对待定结果返回退出码 2。网络恢复后可以用原编号和完全相同的参数重新对账。若仍有差异，应先调查业务系统，并按业务规则人工处理。更换编号会被视为新的操作。

系统无法排除最后一次回读之后才出现的延迟写入。签名只证明签发者认可当时的观测摘要。待对账记录保存行主键与内容的 SHA-256 摘要。旧版本遗留的明文快照可继续对账。摘要不提供可逆加密或匿名化保证。妥善保管受限状态目录，尤其是 `receipt.key`、SQLite 数据文件和 WAL。示例未实现外部密钥托管、数据加密或自动回滚。
