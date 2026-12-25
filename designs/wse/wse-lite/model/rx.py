"""RX assembles real Flit payloads and queues complete Tiles for SHA."""

# ruff: noqa: F823, N802 -- captured state and WSE module name.
import pycircuit as ac
from wse.model.flit import Segment
from wse.model.isa import bit_offset
from wse.model.tile import Tile


@ac.module
def Receiver(segment: Segment) -> ac.u2:
    # byte_mem is byte-addressed: each source owns a distinct 1 KiB row.
    payloads = ac.byte_mem[ac.bits[8192]](depth=64 * 1024)
    fifo = ac.queue[Tile](depth=2, ready_policy="local_occupancy")
    produced: ac.u2 = 0
    consumed: ac.u2 = 0

    # Write the final segment and enqueue the complete Tile atomically.
    # A head overwrites the previous payload; only body Flits read memory.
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
            fifo.push(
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

    @ac.method
    def receive() -> Tile:
        tile = fifo.pop()
        consumed = consumed + 1
        return tile

    return produced - consumed
