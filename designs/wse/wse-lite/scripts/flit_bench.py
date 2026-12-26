"""Check parallel outputs, arbitration and source retry on one Flit router."""

# ruff: noqa: F823, N802 -- captured state and System name.
import pycircuit as ac
from wse.model.flit import Command, Config, Edge, Flit, Packet, Port, Router
from wse.model.tile import Tile


@ac.module
def CheckFlitRouter():
    tick: ac.u64 = 0
    cfg = Config(flit_bytes=64, depth=1, hop=1, inject=1, eject=1, policy=0)
    empty = Port(
        valid=0,
        flit=Flit(
            transfer=0, src=0, dst=0, seq=0, size=1, last=1, data=0, addr=0, counter=0
        ),
    )
    # Node 9 is (1, 1). On cycle 0 the east input heads north and the west
    # input heads east. The later pair both request the south output.
    east_input = Port(
        valid=(tick == 0) | (tick == 4),
        flit=Flit(
            transfer=10 if tick == 0 else 11,
            src=10,
            dst=1 if tick == 0 else 17,
            seq=0,
            size=64,
            last=1,
            data=0,
            addr=0,
            counter=0,
        ),
    )
    west_input = Port(
        valid=(tick == 0) | (tick == 4),
        flit=Flit(
            transfer=20 if tick == 0 else 21,
            src=8,
            dst=10 if tick == 0 else 17,
            seq=0,
            size=64,
            last=1,
            data=0,
            addr=0,
            counter=0,
        ),
    )
    # The local four-Flit packet uses a two-cycle interval. The east output
    # pause fills the local slot. Retry at 14 moves the third injection to 16.
    command = Command(
        valid=(tick >= 10) & (tick <= 18),
        transfer=30,
        dst=10,
        start=10,
        length=256,
        interval=2,
    )
    # A head can enter reassembly while RX is full. The tail arrives at
    # cycle 4 and must hold until RX has room at 6. Header fields travel
    # only in the first Flit. Data from both Flits must survive the stall.
    ingress = Port(
        valid=(tick == 1) | (tick == 3),
        flit=Flit(
            transfer=40,
            src=1,
            dst=9,
            seq=0 if tick == 1 else 1,
            size=64 if tick == 1 else 1,
            last=tick == 3,
            data=51 if tick == 1 else 171,
            addr=1020 if tick == 1 else 0,
            counter=2 if tick == 1 else 0,
        ),
    )
    snapshot = Tile(x=2, y=1, dst=0, data=9, length=256, counter=0)
    north, east, south, west, obs, segment = Router(
        cfg,
        tick,
        9,
        Packet(command=command, tile=snapshot, replay=0),
        tick >= 6,
        Edge(port=ingress, space=1),
        Edge(port=east_input, space=(tick < 11) | (tick >= 13)),
        Edge(port=empty, space=(tick != 5) & (tick != 6)),
        Edge(port=west_input, space=1),
    )

    @ac.rule
    def check_delivery() -> None:
        if tick == 0:
            assert ~obs.occupied, "reset clears queued and partially received Flits"
        assert obs.north.sent == ((tick == 2) | (tick == 6)), "wrong delivery cycle"
        assert obs.north.blocked == ((tick == 4) | (tick == 5)), "RX stall"
        assert obs.completed.valid == (tick == 6), "tail completes once"
        assert segment.valid == obs.north.sent, "only accepted data reaches RX"
        if tick == 2:
            assert (segment.offset == 0) & (segment.flit.data == 51), "head"
        if tick == 6:
            assert obs.completed.length == 65, "partial tail size"
            assert (segment.counter == 2) & (segment.addr == 1020), "header lost"
            assert (segment.offset == 64) & (segment.flit.data == 171), "tail"

    @ac.rule
    def check_outputs() -> None:
        expected_east = (
            (tick == 1) | (tick == 13) | (tick == 15) | (tick == 17) | (tick == 19)
        )
        assert north.port.valid == (tick == 1), "north output timing"
        assert east.port.valid == expected_east, "east output timing"
        assert south.port.valid == ((tick == 7) | (tick == 8)), "south output timing"
        assert west.port.valid == 0, "unexpected west output"
        if tick == 1:
            assert north.port.flit.transfer == 10, "parallel north transfer"
            assert east.port.flit.transfer == 20, "parallel east transfer"
            assert obs.east.sent & obs.west.sent, "two independent inputs advance"
        if (tick == 5) | (tick == 6):
            assert obs.east.blocked & obs.west.blocked, "south backpressure"
            assert ~(obs.east.sent | obs.west.sent), "blocked inputs must hold"
        if tick == 7:
            assert south.port.flit.transfer == 11, "stall preserves first winner"
        if tick == 8:
            assert south.port.flit.transfer == 21, "next contender advances"
        if (tick >= 13) & east.port.valid:
            expected: ac.u32 = (
                0 if tick == 13 else 1 if tick == 15 else 2 if tick == 17 else 3
            )
            assert east.port.flit.transfer == 30, "local transfer identity"
            assert east.port.flit.seq == expected, "no lost or repeated Flits"
            assert east.port.flit.last == (tick == 19), "single packet tail"

    @ac.rule
    def check_source() -> None:
        expected = (tick == 10) | (tick == 14) | (tick == 16) | (tick == 18)
        assert obs.injected.valid == expected, "successful source injection"
        assert obs.stall == ((tick == 12) | (tick == 13)), "source backpressure"
        if obs.injected.valid:
            seq: ac.u32 = (
                0 if tick == 10 else 1 if tick == 14 else 2 if tick == 16 else 3
            )
            assert obs.injected.flit.seq == seq, "retry preserves sequence"
            assert obs.injected.flit.size == 64, "Flit payload size"
        tick = tick + 1
