"""Static non-wrapping XY mesh. Each Edge carries flits and reverse space."""

# ruff: noqa: F821, F823, N802 -- neighbor connections and captured state
import pycircuit as ac
from wse.model.flit import Command, Config, Edge, Flit, Observation, Port, Router


@ac.module
def Mesh(
    cfg: Config,
    p0: Command,
    p1: Command,
    p2: Command,
    p3: Command,
    p4: Command,
    p5: Command,
    p6: Command,
    p7: Command,
    p8: Command,
    p9: Command,
    p10: Command,
    p11: Command,
    p12: Command,
    p13: Command,
    p14: Command,
    p15: Command,
    p16: Command,
    p17: Command,
    p18: Command,
    p19: Command,
    p20: Command,
    p21: Command,
    p22: Command,
    p23: Command,
    p24: Command,
    p25: Command,
    p26: Command,
    p27: Command,
    p28: Command,
    p29: Command,
    p30: Command,
    p31: Command,
    p32: Command,
    p33: Command,
    p34: Command,
    p35: Command,
    p36: Command,
    p37: Command,
    p38: Command,
    p39: Command,
) -> tuple[
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
    Observation,
]:
    now: ac.u64 = 0

    @ac.rule
    def advance() -> None:
        now = now + 1

    idle = Flit(transfer=0, src=0, dst=0, seq=0, size=0, last=0)
    boundary = Edge(port=Port(valid=0, flit=idle), space=0)

    # Row 0
    n0, e0, s0, w0, o0 = Router(cfg, now, 0, p0, boundary, w1, n8, boundary)
    n1, e1, s1, w1, o1 = Router(cfg, now, 1, p1, boundary, w2, n9, e0)
    n2, e2, s2, w2, o2 = Router(cfg, now, 2, p2, boundary, w3, n10, e1)
    n3, e3, s3, w3, o3 = Router(cfg, now, 3, p3, boundary, w4, n11, e2)
    n4, e4, s4, w4, o4 = Router(cfg, now, 4, p4, boundary, w5, n12, e3)
    n5, e5, s5, w5, o5 = Router(cfg, now, 5, p5, boundary, w6, n13, e4)
    n6, e6, s6, w6, o6 = Router(cfg, now, 6, p6, boundary, w7, n14, e5)
    n7, e7, s7, w7, o7 = Router(cfg, now, 7, p7, boundary, boundary, n15, e6)

    # Row 1
    n8, e8, s8, w8, o8 = Router(cfg, now, 8, p8, s0, w9, n16, boundary)
    n9, e9, s9, w9, o9 = Router(cfg, now, 9, p9, s1, w10, n17, e8)
    n10, e10, s10, w10, o10 = Router(cfg, now, 10, p10, s2, w11, n18, e9)
    n11, e11, s11, w11, o11 = Router(cfg, now, 11, p11, s3, w12, n19, e10)
    n12, e12, s12, w12, o12 = Router(cfg, now, 12, p12, s4, w13, n20, e11)
    n13, e13, s13, w13, o13 = Router(cfg, now, 13, p13, s5, w14, n21, e12)
    n14, e14, s14, w14, o14 = Router(cfg, now, 14, p14, s6, w15, n22, e13)
    n15, e15, s15, w15, o15 = Router(cfg, now, 15, p15, s7, boundary, n23, e14)

    # Row 2
    n16, e16, s16, w16, o16 = Router(cfg, now, 16, p16, s8, w17, n24, boundary)
    n17, e17, s17, w17, o17 = Router(cfg, now, 17, p17, s9, w18, n25, e16)
    n18, e18, s18, w18, o18 = Router(cfg, now, 18, p18, s10, w19, n26, e17)
    n19, e19, s19, w19, o19 = Router(cfg, now, 19, p19, s11, w20, n27, e18)
    n20, e20, s20, w20, o20 = Router(cfg, now, 20, p20, s12, w21, n28, e19)
    n21, e21, s21, w21, o21 = Router(cfg, now, 21, p21, s13, w22, n29, e20)
    n22, e22, s22, w22, o22 = Router(cfg, now, 22, p22, s14, w23, n30, e21)
    n23, e23, s23, w23, o23 = Router(cfg, now, 23, p23, s15, boundary, n31, e22)

    # Row 3
    n24, e24, s24, w24, o24 = Router(cfg, now, 24, p24, s16, w25, n32, boundary)
    n25, e25, s25, w25, o25 = Router(cfg, now, 25, p25, s17, w26, n33, e24)
    n26, e26, s26, w26, o26 = Router(cfg, now, 26, p26, s18, w27, n34, e25)
    n27, e27, s27, w27, o27 = Router(cfg, now, 27, p27, s19, w28, n35, e26)
    n28, e28, s28, w28, o28 = Router(cfg, now, 28, p28, s20, w29, n36, e27)
    n29, e29, s29, w29, o29 = Router(cfg, now, 29, p29, s21, w30, n37, e28)
    n30, e30, s30, w30, o30 = Router(cfg, now, 30, p30, s22, w31, n38, e29)
    n31, e31, s31, w31, o31 = Router(cfg, now, 31, p31, s23, boundary, n39, e30)

    # Row 4
    n32, e32, s32, w32, o32 = Router(cfg, now, 32, p32, s24, w33, boundary, boundary)
    n33, e33, s33, w33, o33 = Router(cfg, now, 33, p33, s25, w34, boundary, e32)
    n34, e34, s34, w34, o34 = Router(cfg, now, 34, p34, s26, w35, boundary, e33)
    n35, e35, s35, w35, o35 = Router(cfg, now, 35, p35, s27, w36, boundary, e34)
    n36, e36, s36, w36, o36 = Router(cfg, now, 36, p36, s28, w37, boundary, e35)
    n37, e37, s37, w37, o37 = Router(cfg, now, 37, p37, s29, w38, boundary, e36)
    n38, e38, s38, w38, o38 = Router(cfg, now, 38, p38, s30, w39, boundary, e37)
    n39, e39, s39, w39, o39 = Router(cfg, now, 39, p39, s31, boundary, boundary, e38)

    return (
        o0,
        o1,
        o2,
        o3,
        o4,
        o5,
        o6,
        o7,
        o8,
        o9,
        o10,
        o11,
        o12,
        o13,
        o14,
        o15,
        o16,
        o17,
        o18,
        o19,
        o20,
        o21,
        o22,
        o23,
        o24,
        o25,
        o26,
        o27,
        o28,
        o29,
        o30,
        o31,
        o32,
        o33,
        o34,
        o35,
        o36,
        o37,
        o38,
        o39,
    )
