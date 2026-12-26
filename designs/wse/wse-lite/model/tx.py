"""TX owns complete Tile snapshots until their last Flit enters the network."""

# ruff: noqa: F823, N802 -- captured state and WSE module name.
import pycircuit as ac
from wse.model.flit import Command, Packet, Port
from wse.model.tile import Tile


@ac.module
def Transmitter(
    now: ac.u64, node: ac.u6, injected: Port
) -> tuple[Packet, Command, ac.u1]:
    # Read the front snapshot on every injection attempt; only a tail retires it.
    slots: ac.table[2, Packet] = 0
    issued: ac.u26 = 0
    retired: ac.u26 = 0
    count = issued - retired

    @ac.method(guard=lambda tile: (issued - retired) < 2)
    def send(tile: Tile) -> None:
        # Three X bits on both meshes, with source identity in the low six bits.
        command = Command(
            valid=1,
            transfer=ac.concat(issued, node),
            dst=ac.concat(tile.y, tile.x),
            start=now + 1,
            length=tile.length,
            interval=1,
        )
        slots[issued[0:1]] = Packet(command=command, tile=tile, replay=0)
        issued = issued + 1

    @ac.rule(guard=lambda: (count != 0) & injected.valid & injected.flit.last)
    def retire() -> None:
        retired = retired + 1

    empty: Packet = 0
    head = slots[retired[0:1]] if count != 0 else empty
    # Preserve the latest committed enqueue even if HALT precedes injection.
    latest = slots[~issued[0:1]].command
    return head, latest, count != 0
