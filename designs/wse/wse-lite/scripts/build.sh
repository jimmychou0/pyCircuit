#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="$root/.pycircuit_out/mesh"
sdk=${PYC_TOOLCHAIN_ROOT:-"$root/../../../.pycircuit_out/install"}
compiler="$sdk/bin/pycircuit"
mkdir -p "$out"

units=()
imports=()
for name in isa router node mesh; do
  "$compiler" compile -c "$root/model/$name.py" --source-root "$root" --package-prefix wse \
    "${imports[@]}" -o "$out/$name" --replace
  units+=("$out/$name")
  imports+=(-I "$out/$name")
done

emit() {
  local prefix=$1 top=$2
  shift 2
  "$compiler" link "$@" --top "$top" --target gfir -o "$out/${prefix}gfir" --replace
  "$sdk/bin/pycircuit-emit" "$out/${prefix}gfir/design.gfir.mlir" --input-stage gfir \
    --target cpp > "$out/${prefix}cpp.json"
  python3 "$root/../../../tests/compiler/lit/CodeGen/Inputs/unpack_bundle.py" \
    "$out/${prefix}cpp.json" "$out/${prefix}cpp"
}

emit "" wse.model.mesh.Mesh "${units[@]}"
"$compiler" compile -c "$root/model/flit.py" --source-root "$root" --package-prefix wse \
  -o "$out/flit" --replace
emit noc- wse.model.flit.Station "$out/flit"

cmake -S "$root/scripts" -B "$out" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -Dpycircuit_DIR="$sdk/share/pycircuit/cmake"
cmake --build "$out" --target wse-mesh wse-noc --parallel "${CMAKE_BUILD_PARALLEL_LEVEL:-4}"
