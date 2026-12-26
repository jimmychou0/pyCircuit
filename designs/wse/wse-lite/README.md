# WSE-Lite Flit 级 NoC 仿真

用 `transfers` 回放编译器给出的通信计划，比较同一张 5×8 Mesh 上不同放置和发流时刻的影响。输入指定物理源、目的、字节数和最早注入拍。网络逐拍计算每个 Flit 的路径、等待和接收时刻。主要比较指标是所有包中最晚的接收拍。

## 运行 40 核通信计划

在 `designs/wse/wse-lite` 下运行。已有可执行文件时直接换 JSON 即可。`--sim` 默认指向 `.pycircuit_out/mesh_5x8/wse-mesh`。下面的例子采用 dev 上验证过的 16 MiB 进程栈，设置仅在子 Shell 内生效。

```bash
(
  ulimit -s 16384
  python3 scripts/run.py workloads/shared.json --out-dir .pycircuit_out/shared --trace
  python3 scripts/run.py workloads/disjoint.json --out-dir .pycircuit_out/disjoint --trace
  python3 scripts/verify_flit.py
)
```

两份计划都传输两块 1 KiB 数据。先比较 `summary.json` 中的 `execution_cycles`，再通过 `links.csv` 和 Perfetto 检查共享链路 2→10 上的竞争。输入、输出及 `--hardware` 的配置见[通信计划指南](docs/flit.md)。硬件参数是待校准的模型假设，比较方案时应保持参数和二进制一致。

## 网络边界

```text
transfers ───────────┐
                     ├─→ 拆包 → 注入 FIFO → XY Mesh → 按源检查片序号和长度 → 尾片接收事件
cores → TX 快照 ─────┘                                  │
                                                       └─→ RX 重组数据 → SRAM 写回与通知
```

两种输入共用 [Node](model/node.py) 中的同一个 [Router](model/flit.py)。回放只传通信描述符，接收节奏由 `eject_interval` 控制。TX 快照和 RX 完整 Tile 队列用于对接现有核程序，其容量不参与通信计划回放。网络接收事件只表示目的端已收齐一包。

本地 LOAD 和 STORE 不产生跨核流量。远端读的请求与响应、远端写的数据由外部流量源按协议分别提供。回放不会按请求到达时间自动生成响应，也不会推导计算依赖。若调用者只提供给定时刻的数据包，结果仅覆盖这些数据包。

## 从源码构建

需要 Python 3.11+、CMake 3.25+、Ninja 和 C++20。按[安装说明](../../../docs/getting-started/installation.md)准备 SDK。默认安装位置为仓库的 `.pycircuit_out/install`，也可以用 `PYC_TOOLCHAIN_ROOT` 指向已安装的 SDK。

40 核构建依赖 pyCircuit [#463](https://github.com/PTO-ISA/pyCircuit/issues/463)、[#464](https://github.com/PTO-ISA/pyCircuit/issues/464) 和 [#465](https://github.com/PTO-ISA/pyCircuit/issues/465)。dev 验证使用基于 `86085c55` 并含 `42ad157d`、`4417ac1b` 的 SDK。当前 [SDK 锁定文件](pycircuit.lock.json) 仅记录基础版本。等待上游支持期间，请使用已有验证环境。dev 的 40 核可执行文件用 Clang `-O0` 构建，默认 8 MiB 栈不足，标准 Release 构建仍待验证。

具备上述编译器支持后，可按以下入口构建默认 Release 版本。

```bash
bash scripts/build.sh mesh_5x8
```

## 核程序集成验证

`cores` 用于验证真实数据、写回、通知和 BSP。3×3 用例可用下列命令运行。40 核程序使用 `python3 scripts/verify.py --mesh-5x8`。核程序停机时可能仍有数据在途，应同时检查 `network.network_drained`。

```bash
bash scripts/build.sh
python3 scripts/run.py workloads/copy.json
python3 scripts/run.py workloads/relay.json --out-dir .pycircuit_out/relay --trace
python3 scripts/run.py workloads/bsp.json
python3 scripts/verify.py
```

[模型规格](docs/spec.md)说明各模块的职责和完成条件。[使用指南](docs/usage.md)和[通知语义](docs/notifications.md)说明核侧用例。`bash scripts/test.sh` 构建并检查 3×3 核程序和独立 Router/BSP 场景。
