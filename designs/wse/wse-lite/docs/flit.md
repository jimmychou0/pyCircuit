# 40 核 Flit 级 NoC 回放

给定物理核放置和发流时间表，仿真器逐拍计算每片 Flit 何时能注入、走过哪些链路、在哪里等待，以及目的端何时收齐整包。可用它比较编译器产生的不同调度方案。比较时保持硬件配置和仿真器版本一致。

## 第一次比较

在 `designs/wse/wse-lite` 下按 [README](../README.md#40-核-flit-级-noc) 构建并运行 [共享链路](../workloads/shared.json) 和 [分离链路](../workloads/disjoint.json) 两份计划。两笔 1 KiB 传输同时请求，第一笔固定为 0→18。只改变第二笔的目的核。

| 第二笔传输 | 两条路径的公共链路 | 最忙单向链路占用 | 最后接收拍 | 执行拍数 |
| --- | --- | ---: | ---: | ---: |
| 4→26 | 2→10、10→18 | 32 拍 | 36 | 37 |
| 4→30 | 无 | 16 拍 | 21 | 22 |

两份计划都传 2048 B、32 片，分别走 4 跳和 5 跳，合计 144 次链路传输、9216 B·hop。默认配置下，第 3 拍来自东、西的两片在 Router 2 争用南向出口。东侧先走，之后逐片轮换。2→10 和 10→18 各忙 32 拍，但前者出现 31 次仲裁等待，后者为 0。只看利用率会把两条链路都当成竞争点。

在 Perfetto 打开 `.pycircuit_out/shared/trace.perfetto.json`，展开 Router 2 的 `link 2 → 10` 和 `arbitration 2 → 10` 轨道。点击事件查看 `ir_id`、片号 `seq` 和原始拍号 `cycle`。图中 1 µs 代表 1 仿真拍，未假设芯片频率。

## 输入计划

`python3 scripts/run.py <plan.json>` 默认只向标准输出打印摘要。每份文件只用一种输入，Flit 回放用 `transfers`，原有核程序用 [`cores`](usage.md)。构建完成后可直接换 JSON。

```json
{
  "schema_version": "wse-lite-noc/1",
  "topology": {"rows": 5, "cols": 8, "order": "XY", "wrap": false},
  "injection": {"epoch": "reset_release_cycle_0", "payload_bytes_per_flit": 64},
  "transfers": [
    {"ir_id": "tile_001", "src_core": 0, "dst_core": 18, "start_cycle": 0,
     "payload_bytes": 1024, "flit_interval_cycles": 1}
  ]
}
```

- 一条记录是一包单播。`ir_id` 为全局唯一的非空字符串。物理核号 0 到 39，坐标为 `(id % 8, id // 8)`。只接受 5×8 非环绕 XY 拓扑。其他拓扑需先重新放置任务。
- `start_cycle` 是复位释放后首片允许进入本地输入的最早拍，从 0 起算。不同源并发，同一源按请求拍、原数组下标排序，一次发完一包。包内每片的最早注入拍由上一片**实际成功注入**的拍号加间隔得到。间隔为 2 时，若拍 12、13 受阻，前三片可在拍 10、14、16 注入。
- `payload_bytes` 和 `flit_interval_cycles` 都是 1 到 4294967295 的整数。每包按配置的有效载荷向上取整，尾片保留实际字节数。可选 `flit_count` 必须匹配，`expected_route` 仅用于比对实际经过的核号序列，含首尾。
- 可附带顶层 `logical_to_physical` 和逐笔 `ir_file`、`src_logical_core`、`dst_logical_core`、`wave_id`、`flow_id`、`src_offset_bytes`、`dst_offset_bytes`。回放只使用物理核号，不执行 IR、不重新映射、不按波次插入屏障。接力通信要逐段给出合法请求时刻。

## 可配置的硬件假设

[默认参数](../configs/flit_5x8.json) 供首版比较使用，尚待硬件校准。用 `--hardware path/to/params.json` 覆盖部分字段，例如 `{"hop_cycles": 2, "input_depth": 4}`。参数在一次运行中保持固定。

| 字段 | 默认值 | 模型含义与范围 |
| --- | --- | --- |
| `payload_bytes_per_flit` | 64 | 每片 1 到 64 B，计划中同名字段必须一致。头尾信息按旁带传输 |
| `input_depth` | 2 | 每个方向和本地注入各 1 到 8 个槽，包含在途片。拍初已满时，同拍出队也不接受新片 |
| `hop_cycles` | 1 | 物理链路接受到下一跳可申请出口的间隔，1 到 255 拍。本地注入到首次申请固定 1 拍 |
| `inject_interval` | 1 | 同一源两次成功注入的最小拍距，1 到 255。包内取它和计划间隔的较大值 |
| `eject_interval` | 1 | 每核两次成功接收的最小拍距，1 到 255。停收可逐跳反压到源 |
| `arbitration` | `round_robin` | 逐片轮询。也可设 `fixed` 固定优先级，或 `packet_round_robin` 锁定出口至尾片，包内空拍也保留 |

[Mesh](../model/flit_5x8.py) 连接 40 个 [Router](../model/flit.py)，共 134 条单向链路。固定先 X 后 Y，无多播，每方向每拍最多一片。每个输入只有一个 FIFO。五个出口独立仲裁，输入优先级初始为本地、北、东、南、西，轮询只在成功传输后更新。改变载荷宽度不会增加每拍可并发的片数。链路的 `Port.valid` 表示本拍实际传送一片，反向的 `Edge.space` 表示接收端的链路槽位尚有剩余。链路用带到达拍的槽位表建模，以便在运行时改变容量和延迟。无竞争、默认配置下，首片在拍 s 注入，经过 H 跳，首片在 s+H+1 接收，连续 F 片的尾片在 s+H+F 接收。

[驱动](../scripts/traffic.py) 校验计划，[Host](../scripts/flit_host.cpp) 按源提供描述符，保持到尾片注入，推进生成的电路并检查实际事件。拆包、发片节奏、链路时延、选路、仲裁、反压和按源重组都由 pyCircuit 完成。目的核接受尾片时产生一次完成事件。所有请求完成、队列和重组状态清空才成功。

## 结果与边界

指定 `--out-dir DIR` 保存报告。为不同方案使用独立目录。只用本次成功返回的结果排名。默认上限为 100 万拍，可用 `--max-cycles N` 调整。超时时进程失败并报告未完成的 ID、收发片数、最后进展拍及截止拍仍受阻的各片及出口。

| 文件 | 观察内容 |
| --- | --- |
| `summary.json` | 硬件参数、输入与可执行文件 SHA-256、收发量、逐跳流量和最晚完成的全部 ID。`execution_cycles` 为最后接收拍加一，`active_cycles` 扣除初始空闲 |
| `transfers.csv` | 逐笔路径、首尾片注入和接收拍、首条链路通过拍、收发量。同核传输的首条链路拍留空。源端等待前一包与注入受阻分别计数 |
| `links.csv` | 全部 134 条有向链路的成功传输、有效字节、忙碌拍和利用率。仲裁落选和下游停收按等待的输入逐拍累加，可超过执行拍数。摘要另含本地出口等待 |
| `trace.perfetto.json` | 加 `--trace` 导出请求、注入、源阻塞、仲裁落选、下游阻塞、逐跳传输和接收事件 |

回放只传元数据，检查片序号、有效字节、路径与整包完成。未模拟真实数据、核计算、SRAM 写回、SHA 通知和 BSP 依赖。网络收齐不能用来判定远端数据已可见，也不能据此推断完整 Kernel 耗时。原有核程序仍走 Tile 传输路径。
