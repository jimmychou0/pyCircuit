# WSE-Lite Mesh

WSE-Lite 用同一个 pyCircuit Mesh 执行核程序和通信计划。每个 Node 连接独立的 Core、TX、Flit Router、RX、LocalSRAM、SHA 和 SSA，支持 3×3 和 5×8 两种规模。`cores` 装载核程序，`transfers` 提供定时通信请求，两种输入共用 [驱动](scripts/run.py)、[C++ Host](scripts/host.cpp)、拆包、路由、仲裁和链路模型。

核程序发送的真实数据逐片经过网络。目的节点的 RX 重组 Tile，LocalSRAM 按行写回。提交最后一行时，SHA 递增计数，达到订阅阈值后通知 SSA。等待或停机的核仍可转发和接收数据。

## 快速运行

按[安装说明](../../../docs/getting-started/installation.md)从当前仓库构建 pyCircuit SDK。构建需要 Python 3.11+、CMake 3.25+、Ninja 和 C++20。SDK 默认在仓库的 `.pycircuit_out/install`，也可用 `PYC_TOOLCHAIN_ROOT` 指定绝对路径。

```bash
cd designs/wse/wse-lite
bash scripts/build.sh
python3 scripts/run.py workloads/copy.json
python3 scripts/run.py workloads/relay.json --out-dir .pycircuit_out/relay --trace
python3 scripts/run.py workloads/bsp.json
```

[接力负载](workloads/relay.json)让核 0 向核 1 发送跨 SRAM 行的九字节数据。核 1 等待写回、读取数据，再从接收地址发送给核 2。核 2 等待自己的通知后读取最终数据。这个依赖由程序和目的端写回建立。

## 5×8 Mesh

3×3 节点编号为 `3 * y + x`，5×8 为 `8 * y + x`。两种规模使用相同的 Core、Router 和 BSP 语义。每个节点有 100 MiB 同步 SRAM，行宽为 1024 B。

```bash
bash scripts/build.sh mesh_5x8
python3 scripts/run.py workloads/mesh_5x8.json
python3 scripts/run.py workloads/shared.json --out-dir .pycircuit_out/shared --trace
python3 scripts/run.py workloads/disjoint.json --out-dir .pycircuit_out/disjoint --trace
```

`cores` 根据核数选择仿真器。`transfers` 当前接受 5×8 拓扑。调整[硬件参数](configs/flit_5x8.json)时用 `--hardware` 指定覆盖文件，修改程序或通信计划无需重编译。

## 文档与验证

| 内容 | 入口 |
| --- | --- |
| 核程序、指令和接力示例 | [使用指南](docs/usage.md) |
| Core、Router、RX 与写回关系 | [模型规格](docs/spec.md) |
| 通信计划、硬件参数和报告 | [Flit 网络指南](docs/flit.md) |
| 计数器、订阅与事件消费 | [通知语义](docs/notifications.md) |
| 模型 | [Core](model/core.py)、[Node](model/node.py)、[Router](model/flit.py)、[3×3 Mesh](model/mesh_3x3.py)、[5×8 Mesh](model/mesh_5x8.py) |

以下命令是验证入口，构建后的实际运行结果才是当前版本的证据。

```bash
python3 scripts/verify.py
bash scripts/test.sh
python3 scripts/verify.py --mesh-5x8
python3 scripts/verify_flit.py
```
