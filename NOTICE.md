# Code and data credits

Portions of FlowGuard are adapted from software by MLDSAI Inc., Richard Abrich, and contributors. Copyright (c) 2023 MLDSAI Inc., Richard Abrich, and contributors. The [MIT license](LICENSE) is reproduced in full.

[Source snapshot 22e2b3f](https://api.github.com/repositories/627024850/commits/22e2b3f18810ba74510e77fd57e8f80ad0593e6d) · [package license](https://api.github.com/repositories/627024850/contents/packages/verify/LICENSE?ref=22e2b3f18810ba74510e77fd57e8f80ad0593e6d)

| Files in this repository | Material used from the verification package | Changes |
| --- | --- | --- |
| [compiler.py](flowguard/compiler.py), [test_binding.py](tests/test_binding.py) | `jit.py` parameter binder, plan persistence and selected `test_jit.py` tests | Smaller plan schema, signed program digest, separate execution engine |
| [surgical_heal.py](flowguard/surgical_heal.py), [tests](tests/test_surgical_heal.py) | `surgical_heal.py` and its selector repair and patch trust tests | Local imports, schema namespace, Unicode tokenization, formatting |
| [audit.py](benchmarks/audit.py) | `audit.py` trial schedule, Run and Report types, scoring, text report and exit status | Local format identifier, no proxy, isolated browser driver and separate test judge |

The [benchmark guide](benchmarks/README.md) documents each workload and its inputs. The [message task manifest](benchmarks/openemr/README.md) identifies the pinned source tasks and saved-row judge. The [persistence workload](benchmarks/effect/README.md) fetches the original service, replay harness, license and independent judge into a temporary directory. The [delayed-commit schedule](benchmarks/lost_response/README.md) uses synthetic task definitions from Richard Abrich, [Screenshots Are Not State, v3](https://arxiv.org/abs/2611.39728v3). The local HTTP client and application are separate implementations.
