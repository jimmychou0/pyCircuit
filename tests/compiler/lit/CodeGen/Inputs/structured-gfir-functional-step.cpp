// SPDX-License-Identifier: BSD-3-Clause
#include "pycircuit_system.hpp"

#include <cstdint>
#include <cstdlib>
#include <initializer_list>

int main() {
#ifndef PYC_ATOMIC_STEP
  pyc_root root("count");
#endif
  for (unsigned old : {0u, 1u, 255u}) {
    const unsigned next = (old + 1) & 255;
    const bool done = next == 2;
#ifdef PYC_ATOMIC_STEP
    pyc_root::pyc_known_outputs output{};
    if (!pyc_root::pyc_try_evaluate_known({static_cast<std::uint8_t>(old)}, output) ||
        output.next != next || output.done != done)
      std::abort();
#else
    root.total = decltype(root.total)::known(gfsim::Bits<8>{old});
    root.Work();
    if (!root.next.isFullyKnown() || root.next.value().value() != next ||
        !root.done.isFullyKnown() || root.done.value().value() != done)
      std::abort();
#endif
  }
}
