"""Sync Home Agent matching Tile writebacks to subscriptions by counter ID."""

# ruff: noqa: F823, N802 -- captured state and WSE module name.
import pycircuit as ac
from wse.model.isa import bit_offset, row_space
from wse.model.ssa import SSA
from wse.model.rx import Receiver
from wse.model.tile import Tile


@ac.struct
class Subscription:
    target: ac.u32
    spr: ac.u2


@ac.struct
class SubscribeRequest:
    enabled: ac.u1
    counter: ac.u2
    slot: Subscription


@ac.struct
class WritebackState:
    counts: ac.table[4, ac.u32]
    partial: ac.u1


@ac.module
def SHA(rx: Receiver, sub: SubscribeRequest, ssa: SSA) -> WritebackState:
    tile: Tile = 0
    counts: ac.table[4, ac.u32] = 0
    slots: ac.table[4, Subscription] = 0

    @ac.method
    def Subscribe() -> ac.u1:
        c = sub.counter
        assert counts[c] >= slots[c].target, "C armed"
        slots[c] = sub.slot
        return counts[c] >= sub.slot.target

    @ac.method
    def writeback() -> Tile:
        if tile.length == 0:
            tile = rx.receive()
        request = tile
        space = row_space(tile.dst[0:10])
        if tile.length > space:
            advance: ac.u27 = space
            tile.dst = tile.dst + advance
            tile.data = tile.data >> bit_offset(space)
            tile.length = tile.length - space
        else:
            c = tile.counter
            assert counts[c] != 0xFFFFFFFF, "counter overflow"
            counts[c] = counts[c] + 1
            # A simultaneous Subscribe is visible to the final write.
            slot = sub.slot if sub.enabled & (sub.counter == c) else slots[c]
            # Counts advance by one, so each target is crossed exactly once.
            if counts[c] == slot.target:
                ssa.Notify(slot.spr)
            tile.length = 0
        return request

    return WritebackState(counts=counts, partial=tile.length != 0)
