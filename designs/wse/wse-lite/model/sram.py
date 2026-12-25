"""Packing for the single 1024-byte masked SRAM write port."""

import pycircuit as ac
from wse.model.isa import bit_offset, row_space
from wse.model.tile import Tile


def write_mask(addr: ac.u27, length: ac.u11) -> ac.bits[1024]:
    one: ac.bits[1024] = 1
    return ((one << length) - 1) << addr[0:10]


def remainder(tile: Tile) -> Tile:
    space = row_space(tile.dst[0:10])
    advance: ac.u27 = space
    return Tile(
        x=tile.x,
        y=tile.y,
        dst=tile.dst + advance,
        data=tile.data >> bit_offset(space),
        length=tile.length - space,
        counter=tile.counter,
    )
