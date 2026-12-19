# 持久化故障注入

在本机 HTTP 服务上比较三种读取范围。每次写入前重置合成数据库。[输入清单](scenarios.json)只存故障名和是否预置并发记录两个字段。运行器会与固定版本的场景定义逐项核对。

## 运行

从仓库根目录使用独立的 Python 3.11–3.13 虚拟环境。首次安装依赖和下载脚本需要网络。其后所有业务请求均发往本机，无需模型凭据。

```sh
python -m venv ../effect-env
# 激活新环境，Windows 使用 ..\effect-env\Scripts\Activate.ps1
# Linux 和 macOS 使用 source ../effect-env/bin/activate
python -m benchmarks.effect.run --prepare --out ../reports/effect
```

`--prepare` 从已校验的包元数据读取回放器的发行版名称和版本，用 pip 安装到当前虚拟环境。再次执行可省略此选项。默认每个场景每组执行 9 次。可用 `--rounds 1` 快速检查或用 `--control` 保留原始判定器做对照。每次指定仓库之外的新目录，程序将逐次判定、版本、源码摘要和汇总写入其中的 `effect.json`。

[夹具加载器](fixture.py)从[固定版本的评测目录](https://api.github.com/repositories/627024850/contents/packages/flow/benchmark/effect_e2e?ref=22e2b3f18810ba74510e77fd57e8f80ad0593e6d)下载脚本和[许可](https://api.github.com/repositories/627024850/contents/packages/flow/LICENSE?ref=22e2b3f18810ba74510e77fd57e8f80ad0593e6d)，校验 SHA-256 后从临时目录加载。若已安装依赖且有该版本的本地源码，传入 `--source <源码根目录>/packages/flow` 即可离线运行，校验相同。

## 读写边界

三个组复用原回放器的单步 HTTP 写入、合成服务、故障注入、独立裁判及统计代码。原页面回显组读取应用的成功信号。两组业务回读使用原 REST 读取器或只读 SQL 读取器，将业务字段映射到带表名前缀的主键，交给 [FlowGuard 差异检查](../../flowguard/engine.py)验证单条新增和已有行不变。REST 只覆盖就诊表，SQL 覆盖就诊和账单两张表。独立裁判另开只读连接，比较数据库里全部业务表。

这项测试衡量回读验证器对持久化故障的识别能力。浏览器、LLM、租约和 MCP 不参与。新版回放器可能在写入超时后通过回读确认，因此比较不同版本时要同时检查误停。重复执行确定性故障仅用于核查行为稳定性，不能估算生产故障率。

- `undetected_wrong_rate` 为错误结果中仍报告成功的比例。
- `silent_wrong_action_rate` 为全部执行中错误且报告成功的比例。
- `false_abort_rate` 为正确结果中被判停止的比例。
