# 合成留言工作负载与 OpenEMR 截图判分

[任务清单](tasks.csv)按组别、从零开始的序号和 SHA-256 指纹定义输入。首次运行从 [MLDSAI Inc. 的固定版本](https://api.github.com/repositories/627024850/commits/22e2b3f18810ba74510e77fd57e8f80ad0593e6d) 获取 [MIT 许可](https://api.github.com/repositories/627024850/git/blobs/8b0f2ed3a1ecd5853dddb7ce338d6c0d2e7a27a4)、[合成留言](https://api.github.com/repositories/627024850/git/blobs/3ef5426632b580f0e743c8fb091841cbc8ee7048)、[分位数算法](https://api.github.com/repositories/627024850/git/blobs/caca43d766fb77a29ed1676be073b3b20f26d0c2)及按需加载的[截图判定器](https://api.github.com/repositories/627024850/git/blobs/099f6e68457d5289e0a4cf64f6553043a8d013bc)。[加载脚本](upstream.py)逐文件校验散列，只加载列明的函数、类型及输入常量。源文件和许可默认保存到本机输出目录下的 `sources/`，也可用 `--source` 指向仓库外的专用缓存，校验通过后离线复用。

## 本地浏览器实验

在仓库根目录安装项目及 Chromium。使用系统 Edge 时，可在 PowerShell 执行 `$env:FLOWGUARD_CHANNEL="msedge"` 并跳过浏览器安装。

```sh
python -m pip install -e .
python -m playwright install chromium
python -m benchmarks.openemr.run --out ../local-results/messages --no-ocr
```

- [本地模拟页面](fixture.py)使用 Playwright 拦截全部请求，直接写入临时 SQLite。每次使用新浏览器，共享本轮业务表。执行 8 步表单操作，包含患者检索、打开档案、进入留言、填写业务编号与留言、保存。请只使用合成数据。
- 单独预热一次生成已验证计划，随后使用 `compiled` 的 20 条独立输入回放。加上 `--planner benchmarks.local_model:planner` 可用已启动的本地模型，在 `agent` 组的 10 条输入上逐次选择预审路径，每次使用空的计划缓存。该组别沿用输入集命名，实际测量的是冷选路，两个可选路径分别采用精确匹配和目录检索。
- 每次从调用 FlowGuard 执行器开始计时，包含规划、页面操作、数据库对账、签名和计划写入。浏览器启动、预热、最终截图与 OCR 不计入。统计包含失败任务。模型调用列计数的是规划器调用，单次规划中模型服务内部的行为由所选规划器决定。
- 本机输出目录必须位于仓库外，且为空或尚未创建。每次保存最终截图和一条 `rows.jsonl` 记录，汇总写入 `report.json`。数据库判据为只新增一行预期记录且此前各行保持不变。两组齐全时，耗时变化按 `100 × (1 − 回放组 P50 / 冷选路组 P50)` 计算。

## 本地模型对照

在仓库外准备 [llama.cpp b13435 的 CPU 版](https://github.com/ggml-org/llama.cpp/releases/tag/b13435) 和 [Qwen2.5-0.5B-Instruct Q4_K_M 权重](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf)。将权重保存到项目同级的 `model-lab/qwen.gguf`，校验 SHA-256 为 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`。将可执行文件目录加入本机 PATH 后，在仓库根目录运行。

```sh
llama-server -m ../model-lab/qwen.gguf -a qwen2.5-0.5b-instruct --host 127.0.0.1 --port 18447 -t 4 -c 2048 --parallel 1
```

服务就绪后，在同一工作目录的另一个终端先预热一次，再启动计时实验。

```sh
python -c "from benchmarks.local_model import planner; planner('test', {'default':['exact match'], 'alternate':['directory']})"
python -m benchmarks.openemr.run --out ../local-results/messages-model --planner benchmarks.local_model:planner --no-ocr
```

[本地规划器](../local_model.py)将任务名、路线名和步骤标签发送至回环地址，不传入姓名、实际留言或截图。配置为温度 0、随机种子 42、输出上限 48 个 token，禁用提示缓存。模型从已审核路径中选择一条，基线耗时包含一次本机模型调用。可用下节命令对 `../local-results/messages-model` 进行截图复核。

## 独立截图复核

使用 Python 3.11 或 3.12 安装以下依赖。可在浏览器实验中去掉 `--no-ocr`，也可针对已有截图单独执行。复核不会再次写入业务系统。

```sh
python -m pip install "rapidocr-onnxruntime==1.4.4" "pydantic>=2,<3"
python -m benchmarks.openemr.run --rescore ../local-results/messages --out ../local-results/messages-ocr
```

外部隔离的 OpenEMR 执行器也可以提供同一格式的任务材料。每个 `rows.jsonl` 对象需包含 `arm`、`index`、`wall_s` 和 `planner_calls`。截图按 `compiled_000.png` 或 `agent_000.png` 格式命名，放在同一目录。必须提供完整回放组，可附完整对照组，重复或缺失任务会被拒绝。截图判分独立于执行器自报状态。耗时和调用量仍来自执行器的记录。

本地执行时，`database_confirmed` 统计实际回读成功数。单独复核截图时，`executor_reported_verified` 仅汇总原执行器提供的 `verified`，浏览器通道留空。复核进程只独立判定截图，结果记入 `saved_row_ocr`。

原判定器要求最终截图中 `Content` 表头下的留言与右侧 `New` 状态对齐，忽略空白和大小写后连续匹配至少 16 个字符。原图没有通过时尝试二倍放大。仅在编辑区出现留言不足以通过。

**可比范围**　原研究的 OpenEMR 流程包含登录、查找患者及 18 步像素操作，对照组依据截图逐步推理。本地实验复用任务文本、分组、判分函数和分位数算法，页面、定位方式、模型决策粒度及回读通道均有差异。仅在同一次本地实验的两组间比较耗时。
