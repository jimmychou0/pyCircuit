"""The core enqueues a complete snapshot and SHA consumes a reassembled Tile."""

import pycircuit as ac


@ac.struct
class Tile:
    x: ac.u3
    y: ac.u3
    dst: ac.u27
    data: ac.bits[8192]
    length: ac.u11
    counter: ac.u2
