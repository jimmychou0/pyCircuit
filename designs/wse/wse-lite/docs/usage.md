# WSE-Lite 负载与仿真

本文描述 `cores` 核程序。`cores` 和 [`transfers`](flit.md) 使用同一 Mesh、Router、驱动与 Host。两种输入都支持 `--hardware`、`--out-dir` 和 `--trace`。

以下命令均在 `designs/wse/wse-lite` 目录中运行。首次运行前按[构建说明](../README.md#快速运行)构建仿真器。

## 运行九核示例

运行 JSON 负载时，每次启动都会复位。运行阶段只需要 Python 标准库和已构建的
`.pycircuit_out/mesh_3x3/wse-mesh`。

```bash
python3 scripts/run.py workloads/mesh.json
```

[mesh.json](../workloads/mesh.json) 中，核 0、3、6 向核 8 的不同地址发送五个 Tile，共用计数器 C1。
核 8 用 SPR3 等待 C1 达到 5，随后读回八个字。其余五个核执行 HALT，各自的 Router 继续转发。

| 路径 | Tile 长度 | 核 8 的目的地址 | 读回检查 |
| --- | --- | --- | --- |
| 0 → 1 → 2 → 5 → 8 | 1024 B、65 B | 0、2044 | 第一块首尾为 42、33，第二块前两个字为 42、22 |
| 3 → 4 → 5 → 8 | 1024 B、1024 B | 3072、4096 | 核 3 复用同一源地址，两块首字分别为 7、8 |
| 6 → 7 → 8 | 4 B | 1024 | 寄存器发送的值为 99 |

## 接力传输

```bash
echo '{"payload_bytes_per_flit":4,"input_depth":8}' > .pycircuit_out/relay-hw.json
python3 scripts/run.py workloads/relay.json --hardware .pycircuit_out/relay-hw.json \
  --out-dir .pycircuit_out/relay --trace
```

[relay.json](../workloads/relay.json)让核 0 从地址 1020 发送九字节数据到核 1 的地址 2044。核 1 订阅 C1 并等待完整写回，读出三个字后，从同一接收地址发往核 2 的地址 3068。核 2 订阅 C2 并等待第二次写回。

两个接收端的前两个字应为 `0x44332211` 和 `0x88776655`，第三个字分别为 `0xddeeff99` 和 `0xaabbcc99`。最后一字只有最低字节属于本次数据，其余字节保留原值。通过 `--hardware` 缩小每片载荷或增加每跳延迟，可观察程序依赖和网络延迟共同改变完成时间。

以上配置将九字节拆成 4、4、1 字节三片。以下拍号从程序开始执行时的 0 算起，不含装载。只把 `hop_cycles` 从默认值 1 改成 3，就能观察核 1 的发送时间随上游到达而变化。

| 事件 | 每跳 1 拍 | 每跳 3 拍 |
| --- | --- | --- |
| 核 0 注入首片 | 10 | 10 |
| 核 1 接受尾片 | 14 | 16 |
| 核 1 观察到 C1 递增并完成 WAIT | 17 | 19 |
| 核 1 注入首片 | 28 | 30 |
| 核 2 接受尾片 | 32 | 36 |
| 核 2 观察到 C2 递增并完成 WAIT | 35 | 39 |
| 全核执行总拍数 | 43 | 47 |

`notify` 记录的是指令第一次能看见新计数的拍号。每段接收后要写两行，例如默认每跳 1 拍时核 1 在第 15、16 拍写回，第 17 拍看到计数变化。在 Perfetto 中可以按节点对照 `receive`、`notify`、`wait` 和 `inject`。当前 Core 是顺序执行的简化核，这些拍数只适用于给定程序和模型参数。

## 运行原双核 Copy

```bash
python3 scripts/run.py workloads/copy.json
```

打开 [workloads/copy.json](../workloads/copy.json) 就能看到完整的两段程序。

| 步骤 | 核 0 | 核 1 |
| --- | --- | --- |
| 准备 | MOV 把第一个 16 字节 Tile 放入 R0 | MOV 把累计阈值 2 放入 R0，SUBSCRIBE 用 SPR3 订阅 C1 |
| 发送 | WRITE_NOTIFY 写对端地址 64，再用 MOV 和 WRITE_NOTIFY 写地址 80 | WAIT 等待 SPR3。写回每完成一个完整 Tile，C1 加一 |
| 读取 | HALT 停止取指，发送队列继续推进 | C1 达到 2 后，8 条 LOAD 读取本地地址 64 到 92，分别写入 R0 到 R7，最后 HALT |

立即数给出源数据的位模式。每个 128 位数从最低字节开始写，源端不含 SRAM 读取。
核 1 在订阅时已经保存阈值，等待结束后可以复用 R0。以下是按 FP32 解读接收寄存器的期望结果。

| 目的地址 | 寄存器 | FP32 值 |
| --- | --- | --- |
| 64、68、72、76 | R0、R1、R2、R3 | 1、−2.5、3.25、4 |
| 80、84、88、92 | R4、R5、R6、R7 | 5、6、7、−8 |

驱动输出 JSON。`load_cycles` 记录装载拍数，`execution_cycles` 包含首次观察到全部核 HALT 的一拍，复位另计。
两核 `pc` 分别为 4、11，`halted` 均为 true。核 1 的 `counts` 为 `[0, 2, 0, 0]`。
`regs` 给出 8 个寄存器的无符号整数值，读取时应保留 128 位精度。
用 `python3 scripts/verify.py` 自动核对全部 8 个字、反向发送、计算循环、等待超时、多跳转发、中心节点四向竞争和共享链路上的连续写入。

## BSP 组同步

运行 `python3 scripts/run.py workloads/bsp.json`。示例在顶层用 `"bsp_groups": {"0": [0, 8]}`
把核 0 和核 8 分配到槽 0。两个核都在自己的程序中写入 `{"op": "BSP", "slot": 0}`。
组内所有核到达后，下一拍同时通过，放行持续一拍。再下一拍开始执行后续指令，同一槽可用于下一轮同步。3×3 和 5×8 Mesh 使用相同的规则。

BSP 对齐组内程序进度。网络和写回在等待期间继续推进，写回可以正常递增计数并通知 SPR。需要确认数据已写回时，接收核通过[示例](../workloads/bsp.json)中的订阅与等待建立这一依赖。

## 给 AI 的程序生成示例

把本页和 [copy.json](../workloads/copy.json) 一起提供给 AI，试用下面的请求。

> 参考 copy.json，只输出可直接运行的 JSON。改为核 1 向核 0 发送相同的两个 Tile，
> 目的地址和数据顺序保持不变。把通知计数器改成 C2，核 0 用 SPR1 订阅阈值 2，
> 用 WAIT_ANY 等待这个槽，再把 8 个字读到 R0 至 R7。两个核都要显式 HALT。

将输出保存为 `reverse.json`，运行 `python3 scripts/run.py reverse.json`。
核 0 的 `counts` 应为 `[0, 0, 2, 0]`，R0 到 R7 应与上表一致。

## 输入格式

顶层包含 `cores` 和可选的 `bsp_groups`。`cores` 的每个键对应一个指令数组，数组下标就是 PC。
九核输入使用键 `"0"` 到 `"8"`，节点编号为 `3 * y + x`。每条 WRITE_NOTIFY 都要指定目的坐标 `x` 和 `y`，取值均为 0 到 2。
四十核输入使用键 `"0"` 到 `"39"`，节点编号为 `8 * y + x`，`x` 为 0 到 7，`y` 为 0 到 4。驱动根据核数选择已构建的 `mesh_3x3` 或 `mesh_5x8` 仿真器。
原四核格式保留左上角 2×2 的坐标，程序 0、1、2、3 依次装载到节点 0、1、3、4。输出沿用原程序编号。
兼容原双核格式时只给出键 `"0"` 和 `"1"` 并省略坐标。两核互发，其余节点装载 HALT，输出只列出核 0、1。
每核 1 到 32 条指令，最后一条必须是 `{"op": "HALT"}`，空闲核也要写这一条。
每条指令都有 `op`，其余字段按下表填写。字段名与操作名区分大小写。

| op | 必填字段 | 行为 |
| --- | --- | --- |
| MOV | reg, imm | R[reg] 写入立即数 |
| ADD、MUL | reg, imm | 对 R[reg] 做立即数加法、乘法，保留低 128 位。可选 latency 为 1 到 255 拍，默认 1 |
| LOAD、STORE | reg, addr | 本地 32 位同步读占两拍，写低 32 位占一拍 |
| WRITE_NOTIFY | reg 或 src, x, y, addr, length, counter | 从寄存器低字节或本地 SRAM 地址 src 读取 length 字节，目的端完整写回后递增 counter |
| SUBSCRIBE | counter, reg, spr | 用寄存器低 32 位作累计阈值，订阅本地计数器 |
| WAIT | spr | 等待本节点指定的 SPR 就绪，消费事件并保留计数 |
| WAIT_ANY | mask, reg | 消费掩码中最低编号的就绪 SPR，把编号写入寄存器 |
| BSP | slot | 等待指定组的全部成员到达本轮屏障，随后同拍前进 |
| BNE | reg, imm, target | 寄存器值与立即数不等时跳转到本核 target |
| JMP | target | 无条件跳转到本核 target |
| HALT | 无 | 停止本核取指 |

- `reg` 为 0 到 7。`imm` 为 128 位无符号整数，推荐大数用十六进制字符串，避免精度损失。
- `addr` 和 `src` 是 27 位字节偏移，按 4 字节对齐。每核 100 MiB SRAM 的最后一个字从 `104857596` 开始。
  驱动检查 LOAD、STORE 和 Tile 的完整地址范围。
- `WRITE_NOTIFY` 使用 `reg` 时长度为 1 到 16 字节，使用 `src` 时为 1 到 1024 字节。两者只填一个。
  发送队列有空间时，寄存器发送占一拍，SRAM 发送占三拍，源跨行时占四拍。程序应保持源数据稳定直至读取完成。
- `counter` 和 `spr` 各为 0 到 3。`mask` 为 1 到 15，第 i 位选择 SPR i。每个 SPR 在事件被消费后才能复用，同一计数器最多有一个尚未达标的订阅。
- `bsp_groups` 的键为 `"0"` 到 `"7"`，每个值为非空、无重复的逻辑核号数组。成员编号沿用 `cores` 的映射，四核输入中的逻辑核 2、3 对应物理节点 3、4，四十核输入直接对应节点 0 到 39。
  一个核可加入多个组，运行期间成员固定。BSP 的 `slot` 为 0 到 7，只能引用本核所属的组。配置随程序装载，修改分组后可直接重新运行 JSON。
  成员需要执行 BSP 才能报到。缺席成员导致超时时，驱动报告等待槽和缺席的物理节点号。
- 全部核停机即结束采样。需要保证对端数据已可见时，在接收程序中写出订阅和等待。驱动不会等待在途数据排空，`network.network_drained` 和 `network.pending_nodes` 报告剩余通信状态。
- 九核仿真的执行上限默认 10000 拍，四十核默认 60000 拍，可用 `--max-cycles 100` 修改。超时会报告所有节点的 PC 并以非零状态退出。

## 运行时装载

[运行时驱动](../scripts/run.py) 读取 JSON，逐条校验指令字段，通过标准输入传给
[SDK 主机驱动](../scripts/host.cpp)。后者每拍通过所选 Mesh 的 9 个或 40 个 `ProgramWord` 端口各写一条指令，并装载 BSP 成员配置，
短程序用 HALT 补齐。装载完毕后，各核从 PC 0 自主执行，驱动从 `NodeState` 采样结果。

- `execute` 用本地 PC 取指。SPR 等待、BSP 等待或发送队列无空位时保持 PC。
- `WriteNotify` 将真实数据保存到 TX 快照。Router 逐片注入，尾片成功注入后释放快照。
- Router 按 XY 选路，各出口独立仲裁。输入槽位、链路时延和接收节奏使用同一组运行时硬件参数。
- RX 按源重组接收数据，完整 Tile 进入接收队列。RX 满时阻止接收尾片，反压沿链路传回发送端。
- LocalSRAM 写回优先处理 STORE，每拍最多写一行 1024 B。最后一行提交时 SHA 递增计数并更新 SSA 事件。

运行 `bash scripts/test.sh` 会构建 Mesh、执行 JSON 负载回归，再独立检查[Flit Router 和 BSP 时序](../scripts/bench.py)。

四十核回归先运行 `bash scripts/build.sh mesh_5x8`，再运行 `python3 scripts/verify.py --mesh-5x8`。
