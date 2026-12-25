"""Core and replay requests enter one packetizer, Router and reassembler."""

# ruff: noqa: F821, N802 -- forward connections and WSE module names.
import pycircuit as ac
from wse.model.bsp import BspRequest
from wse.model.core import Core
from wse.model.flit import Command, Config, Edge, Observation, Packet, Router
from wse.model.isa import ProgramWord
from wse.model.rx import Receiver
from wse.model.sha import SHA
from wse.model.sram import LocalSRAM
from wse.model.ssa import SSA
from wse.model.tx import Transmitter


@ac.struct
class Stimulus:
    program: ProgramWord
    command: Command
    replay: ac.u1


@ac.struct
class NodeState:
    pc: ac.u5
    halted: ac.u1
    regs: ac.table[8, ac.bits[128]]
    counts: ac.table[4, ac.u32]
    bsp_ready: ac.u8
    network: Observation
    opcode: ac.u4
    pending: ac.u1
    latest: Command


# ndf: implements=WSE-SPEC-001,WSE-SPEC-002,WSE-SPEC-003,WSE-SPEC-006
@ac.module
def Node(
    cfg: Config,
    now: ac.u64,
    node: ac.u6,
    stimulus: Stimulus,
    bsp_start: ac.u8,
    north: Edge,
    east: Edge,
    south: Edge,
    west: Edge,
) -> tuple[Edge, Edge, Edge, Edge, NodeState, BspRequest]:
    program = stimulus.program
    tx = Transmitter(now, node, network.injected)
    head, latest, tx_pending = tx
    rx = Receiver(segment)
    ssa = SSA()
    sha = SHA(rx, sub, ssa)
    sram = LocalSRAM(program.loading, store, sha)
    core, store, sub, bsp = Core(program, tx, sha, sram, ssa, bsp_start)

    replay = Packet(command=stimulus.command, tile=head.tile, replay=1)
    packet = replay if stimulus.replay else head
    n, e, s, w, network, segment = Router(
        cfg, now, node, packet, rx < 2, north, east, south, west
    )

    state = NodeState(
        pc=core.pc,
        halted=core.halted,
        regs=core.regs,
        counts=sha.counts,
        bsp_ready=bsp.ready,
        network=network,
        opcode=core.opcode,
        pending=tx_pending | (rx != 0) | sha.partial,
        latest=latest,
    )
    return n, e, s, w, state, bsp
