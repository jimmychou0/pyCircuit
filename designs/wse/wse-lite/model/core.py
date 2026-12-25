"""In-order WSE core with a local instruction memory and a shared SRAM read port."""

# ruff: noqa: F823, N802 -- captured state and WSE instruction names.
import pycircuit as ac
from wse.model.bsp import BspRequest, slot_bit
from wse.model.flit import Command, Packet, Port, Segment
from wse.model.isa import (
    SRAM_BYTES,
    ADD,
    BNE,
    BSP,
    HALT,
    JMP,
    LOAD,
    MOV,
    MUL,
    STORE,
    SUBSCRIBE,
    WAIT,
    WAIT_ANY,
    WRITE_NOTIFY,
    Instruction,
    ProgramWord,
    bit_offset,
    row_space,
)
from wse.model.sram import remainder, write_mask
from wse.model.tile import Tile


@ac.struct
class Subscription:
    target: ac.u32
    spr: ac.u2


@ac.struct
class CoreState:
    pc: ac.u5
    opcode: ac.u4
    halted: ac.u1
    regs: ac.table[8, ac.bits[128]]
    counts: ac.table[4, ac.u32]
    pending: ac.u1
    latest: Command


@ac.module
def Core(
    program: ProgramWord,
    now: ac.u64,
    node: ac.u6,
    injected: Port,
    segment: Segment,
    bsp_start: ac.u8,
) -> tuple[CoreState, Packet, ac.u1, BspRequest]:
    # Instruction memory. The host loads one instruction per cycle before execution.
    code: ac.table[32, Instruction] = 0
    groups: ac.u8 = 0

    @ac.rule(guard=lambda: program.loading)
    def load_program() -> None:
        code[program.address] = program.instruction
        groups = program.groups

    # Core fetch and register file. The PC selects the instruction until it retires.
    pc: ac.u5 = 0
    regs: ac.table[8, ac.bits[128]] = 0
    elapsed: ac.u8 = 0
    inst = code[pc]
    value = regs[inst.reg]
    # A blocked BSP keeps the same arrival asserted until its slot starts.
    arrival = slot_bit(inst.slot) if ~program.loading & (inst.op == BSP) else 0

    # WriteNotify. Keep the SRAM snapshot across TX stalls. A register source
    # can go straight to the TX FIFO. Enqueue completes the local instruction.
    payload: ac.bits[8192] = 0

    # SHA commits its counter update with the last row of a remote write.
    subscription = Subscription(target=value[0:32], spr=inst.spr)
    counts: ac.table[4, ac.u32] = 0
    slots: ac.table[4, Subscription] = 0

    @ac.method
    def Subscribe() -> ac.u1:
        c = inst.counter
        assert counts[c] >= slots[c].target, "C armed"
        slots[c] = subscription
        return counts[c] >= subscription.target

    # SSA tracks independent reserve/consume and completion phases.
    reserved: ac.u4 = 0
    requested: ac.u4 = 0
    completed: ac.u4 = 0
    bit_one: ac.u4 = 1

    # One outstanding request per SPR makes a single phase bit sufficient.
    # Core advances the request phase only if it needs a future notification.
    @ac.method
    def Reserve(index: ac.u2, already_ready: ac.u1) -> None:
        assert ~reserved[index], "SPR in use"
        bit = bit_one << index
        reserved = reserved | bit
        if ~already_ready:
            requested = requested ^ bit

    @ac.method
    def Ready() -> ac.u4:
        return reserved & ~(requested ^ completed)

    @ac.method
    def Consume(index: ac.u2) -> None:
        reserved = reserved & ~(bit_one << index)

    # Unlike an ordinary pop the front snapshot is read on every injection
    # attempt. Release it only when the last Flit enters the local link.
    tx_slots: ac.table[2, Packet] = 0
    issued: ac.u26 = 0
    retired: ac.u26 = 0
    count = issued - retired

    @ac.method(guard=lambda tile: (issued - retired) < 2)
    def send(tile: Tile) -> None:
        # Three X bits are used on both physical meshes. The source ID in
        # the low six bits distinguishes simultaneous sends across nodes.
        command = Command(
            valid=1,
            transfer=ac.concat(issued, node),
            dst=ac.concat(tile.y, tile.x),
            start=now + 1,
            length=tile.length,
            interval=1,
        )
        tx_slots[issued[0:1]] = Packet(command=command, tile=tile, replay=0)
        issued = issued + 1

    empty: Packet = 0
    head = tx_slots[retired[0:1]] if count != 0 else empty
    # Observe committed enqueues even if HALT precedes the first injection.
    latest = tx_slots[~issued[0:1]].command

    sram = ac.sync_mem[ac.bits[8192]](depth=SRAM_BYTES >> 10)
    # byte_mem is byte-addressed. Reserve a distinct 1 KiB row per source.
    payloads = ac.byte_mem[ac.bits[8192]](depth=64 * 1024)
    rx = ac.queue[Tile](depth=2, ready_policy="local_occupancy")
    produced: ac.u2 = 0
    consumed: ac.u2 = 0
    depth = produced - consumed
    tail: Tile = 0

    @ac.rule(guard=lambda: (count != 0) & injected.valid & injected.flit.last)
    def retire_tx() -> None:
        retired = retired + 1

    # Write the final segment and enqueue the complete Tile atomically.
    # Only non-head Flits read RAM. The first overwrites any previous data.
    @ac.rule(guard=lambda: segment.valid)
    def assemble() -> None:
        f = segment.flit
        size: ac.u11 = f.size
        length = segment.offset + size
        assert length <= 1024, "Tile exceeds RX capacity"
        source: ac.u16 = f.src
        base = source << 10
        data: ac.bits[8192] = f.data
        if f.seq != 0:
            data = payloads.read(base) | (data << bit_offset(segment.offset))
        if f.last:
            rx.push(
                Tile(
                    x=f.dst[0:3],
                    y=f.dst[3:6],
                    dst=segment.addr,
                    data=data,
                    length=length,
                    counter=segment.counter,
                )
            )
            produced = produced + 1
        else:
            payloads.write(base, data)

    # Local STORE has priority. Keep a crossing Tile until its final row,
    # and commit the counter and subscription with that row's write.
    @ac.rule(guard=lambda: ~program.loading)
    def writeback() -> None:
        if inst.op == STORE:
            dst = inst.addr
            data: ac.bits[8192] = value[0:32]
            length: ac.u11 = 4
        else:
            if tail.length == 0:
                tile = rx.pop()
                consumed = consumed + 1
            else:
                tile = tail
            dst = tile.dst
            data = tile.data
            length = tile.length
            if length > row_space(dst[0:10]):
                tail = remainder(tile)
            else:
                tail.length = 0
                c = tile.counter
                assert counts[c] != 0xFFFFFFFF, "counter overflow"
                counts[c] = counts[c] + 1
                # A simultaneous Subscribe observes this final write.
                slot = (
                    subscription
                    if (inst.op == SUBSCRIBE) & (inst.counter == c)
                    else slots[c]
                )
                if counts[c] == slot.target:
                    completed = completed ^ (bit_one << slot.spr)
        sram.write(
            dst[10:27], data << bit_offset(dst[0:10]), mask=write_mask(dst, length)
        )

    # A blocked wait keeps the PC on the same instruction.
    @ac.rule(guard=lambda: ~program.loading & (inst.op != HALT))
    def execute() -> None:
        op = inst.op
        next_pc = pc + 1
        if op == MOV:
            regs[inst.reg] = inst.imm
        elif (op == ADD) | (op == MUL):
            assert inst.latency > 0
            elapsed = elapsed + 1
            if elapsed < inst.latency:
                next_pc = pc
            else:
                elapsed = 0
                regs[inst.reg] = value + inst.imm if op == ADD else value * inst.imm
        elif op == LOAD:
            assert inst.addr[0:2] == 0
            if elapsed == 0:
                sram.request(inst.addr[10:27])
                elapsed = 1
                next_pc = pc
            else:
                row = sram.result() >> bit_offset(inst.addr[0:10])
                loaded: ac.bits[128] = row[0:32]
                regs[inst.reg] = loaded
                elapsed = 0
        elif op == STORE:
            assert inst.addr[0:2] == 0
        elif op == SUBSCRIBE:
            already_ready = Subscribe()
            Reserve(inst.spr, already_ready)
        elif (op == WAIT) | (op == WAIT_ANY):
            one: ac.u4 = 1
            mask = inst.mask if op == WAIT_ANY else one << inst.spr
            winner, valid = ac.priority_encode(Ready() & mask, order="low")
            if valid:
                Consume(winner)
                if op == WAIT_ANY:
                    result: ac.bits[128] = winner
                    regs[inst.reg] = result
            else:
                next_pc = pc
        elif op == BSP:
            assert (arrival & groups) != 0, "not a member of this BSP group"
            if (arrival & bsp_start) == 0:
                next_pc = pc
        elif op == WRITE_NOTIFY:
            src = inst.src
            dst = inst.addr
            length = inst.length
            assert (length > 0) & (length <= 1024), "invalid Tile length"
            assert dst[0:2] == 0, "unaligned Tile destination"
            space = row_space(src[0:10])
            next_pc = pc
            if inst.from_sram & (elapsed == 0):
                assert src[0:2] == 0, "unaligned Tile source"
                sram.request(src[10:27])
                elapsed = 1
            elif inst.from_sram & (elapsed == 1):
                payload = sram.result() >> bit_offset(src[0:10])
                elapsed = 3
                if length > space:
                    sram.request(src[10:27] + 1)
                    elapsed = 2
            elif inst.from_sram & (elapsed == 2):
                payload = payload | (sram.result() << bit_offset(space))
                elapsed = 3
            else:
                data: ac.bits[8192] = value
                if inst.from_sram:
                    data = payload
                else:
                    assert length <= 16, "Tile exceeds register"
                send(
                    Tile(
                        x=inst.x,
                        y=inst.y,
                        dst=dst,
                        data=data,
                        length=length,
                        counter=inst.counter,
                    )
                )
                elapsed = 0
                next_pc = pc + 1
        elif (op == JMP) | ((op == BNE) & (value != inst.imm)):
            next_pc = inst.target
        pc = next_pc

    state = CoreState(
        pc=pc,
        opcode=inst.op,
        halted=~program.loading & (inst.op == HALT),
        regs=regs,
        counts=counts,
        latest=latest,
        pending=(count != 0) | (depth != 0) | (tail.length != 0),
    )
    return state, head, depth < 2, BspRequest(groups=groups, ready=arrival)
