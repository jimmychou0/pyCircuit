"""Check the Flit Router and BSP independently of the Mesh."""

# ruff: noqa: F823, N802 -- captured state and System name.
import pycircuit as ac
from wse.model.bsp import BspRequest, BspSync, combine
from wse.scripts.flit_bench import CheckFlitRouter


# ndf: verifies=WSE-VER-004
@ac.system(
    samples=(
        # Five rising edges leave a partial packet and three occupied inputs.
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 1),
        (1, 1),
        # Reset restarts the stimulus and DUT. Run the complete scenario.
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
        (0, 0),
        (1, 0),
    )
)
def Exercise():
    CheckFlitRouter()
    tick: ac.u8 = 0
    # Slots 0 and 7 can start together. Their members 0 and 2 then meet
    # in slot 3. Each request stays high through its own start cycle.
    n0 = BspRequest(groups=9, ready=1 if tick < 6 else (8 if tick < 10 else 0))
    n1 = BspRequest(groups=1, ready=1 if (tick >= 2) & (tick < 6) else 0)
    n2 = BspRequest(
        groups=136, ready=128 if tick < 6 else (8 if (tick >= 8) & (tick < 10) else 0)
    )
    n8 = BspRequest(groups=128, ready=128 if (tick >= 4) & (tick < 6) else 0)
    start = BspSync(combine(combine(n0, n1), combine(n2, n8)))

    @ac.rule
    def check_bsp() -> None:
        # Consecutive barriers on slot 0 must not reuse a single release.
        expected: ac.u8 = (
            1 if tick == 3 else 129 if tick == 5 else 8 if tick == 9 else 0
        )
        assert start == expected, "BSP broadcast"
        tick = tick + 1
