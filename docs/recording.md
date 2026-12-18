# 从人工示范导入报销流程

在隔离的测试环境中用合成数据演示一次报销，最后一次点击为“批准”。从 [Chrome DevTools Recorder](https://developer.chrome.com/docs/devtools/recorder/reference#export) 导出 JSON，在离线环境中审核。[示例录制](../examples/recorder.json) 使用虚构域名。导入函数只返回内存中的草稿，不访问该域名、不启动浏览器，也不写入计划缓存。

## 生成并查看草稿

在仓库根目录运行以下 Python 代码。每个输入值都要有唯一对应的示例参数。金额以字符串形式保留小数位。

```python
import json
from pathlib import Path

from flowguard.trace import from_recorder

recording = json.loads(Path("examples/recorder.json").read_text(encoding="utf-8"))
samples = {
    "target": "EMP-042",
    "category": "travel",
    "amount": "128.50",
    "memo": "Station shuttle",
    "operation_id": "DEMO-019",
}
steps = from_recorder(recording, samples, submit_selector="#approve")
print(json.dumps(steps, indent=2, ensure_ascii=False))
```

示例得到 9 步草稿，金额栏的值为 `{{amount}}`，最后一步为 `submit`。请先逐项确认。业务方需要核实“查询员工”和“预览”不会写入业务数据，导入器无法判断按钮背后的服务端行为。即使 CSS 不同，两个选择器也可能指向同一控件。

| 录制内容 | 导入规则 |
| --- | --- |
| 页面 | 忽略开头的 `setViewport`。首次操作必须为 `navigate`，导航限同源 HTTP(S) 静态路径，不能含查询参数或片段。仅保留相对根路径，运行时由受信任的适配器提供站点地址。 |
| 控件 | 采用唯一的简单 CSS，如 `#staff`、`select#category` 或 `[data-testid="review"]`。可以附一个 `aria/` 名称。忽略 XPath、文本和穿透选择器备选项。拒绝跨框架及多级选择器。 |
| 输入 | `change` 的值必须完整匹配一个示例。Recorder 的 [步骤定义](https://github.com/puppeteer/replay/blob/main/src/Schema.ts) 没有为 `change` 单独标注控件类型。审核原生下拉框时，请将其 CSS 明确写成 `select#category` 这样的形式，其余输入按 `fill` 处理。 |
| 点击 | 保留普通主键点击。只允许最后一步点击指定提交控件。保留按钮的无障碍名称前，确认它和实际按钮一致。人工审核并去掉仅用于聚焦输入框的多余点击。 |

录制文件可能包含表单原文和导航参数。仅使用虚构的非敏感值，避免录制登录流程。导入器不负责清洗任意原始录制文件。

## 用独立数据库验证

以下代码接在前一段之后运行，需要安装 Playwright 浏览器。演示系统的报销类型只用于界面校验，数据库只保存员工、金额、备注和操作编号。因此审核后将类型固定为 `travel`。真实系统若持久化类型，应把类型也纳入独立回读。

```python
from tempfile import TemporaryDirectory

from flowguard import Engine, Workflow
from flowguard.demo import demo_session

for step in steps:
    if step.get("selector") == "select#category" and step.get("value") == "{{category}}":
        step["value"] = "travel"

spec = Workflow("recorded", "sandbox", steps)
params = {k: v for k, v in samples.items() if k != "category"}
with TemporaryDirectory() as tmp:
    directory = Path(tmp)
    engine = Engine(directory)
    with demo_session(directory) as (browser, _, read_rows):
        for operation_id in ("DEMO-020", "DEMO-021"):
            request = dict(params, operation_id=operation_id)
            approved = spec.fingerprint(request)  # 仅在隔离演示中自动批准
            result = engine.run(spec, request, browser, read_rows, authorize=approved.__eq__)
            print(result["status"], result["mode"], len(read_rows()))
```

预期依次输出 `verified cold 1` 和 `verified warm 2`。首次回读通过后才会生成缓存，第二笔业务使用新的操作编号回放。临时目录退出时会自动清理。实际部署应使用独立的审批方核对请求指纹，并持久保留受限访问的状态目录。
