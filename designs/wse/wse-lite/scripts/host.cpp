// Runtime input and committed observations for the shared Flit mesh.
#include "pycircuit_system.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace {
using gfsim::Bits;
using gfsim::wire;
using namespace wse::model::flit;
using wse::model::isa::ProgramWord;
using wse::model::node::NodeState;
using wse::model::node::Stimulus;
using Tick = std::uint64_t;
#ifdef WSE_MESH_5X8
constexpr unsigned Rows = 5, Cols = 8;
#else
constexpr unsigned Rows = 3, Cols = 3;
#endif
constexpr unsigned Nodes = Rows * Cols;

unsigned physical(unsigned node) { return (node / Cols) * 8 + node % Cols; }
unsigned dense(unsigned address) {
  if (address / 8 >= Rows || address % 8 >= Cols)
    throw std::runtime_error("Flit address is outside the mesh");
  return (address / 8) * Cols + address % 8;
}
unsigned neighbor(unsigned node, unsigned output) {
  switch (output) {
  case 1:
    if (node >= Cols)
      return node - Cols;
    break;
  case 2:
    if (node % Cols + 1 < Cols)
      return node + 1;
    break;
  case 3:
    if (node + Cols < Nodes)
      return node + Cols;
    break;
  case 4:
    if (node % Cols)
      return node - 1;
    break;
  case 5:
    return node;
  }
  throw std::runtime_error("Flit requested a missing mesh output");
}

struct Transfer {
  unsigned src = 0, dst = 0;
  Tick start = 0, bytes = 0, interval = 0, flits = 0;
  Tick sent = 0, received = 0, sentBytes = 0, receivedBytes = 0;
  Tick firstInject = 0, lastInject = 0, firstLink = 0;
  Tick firstReceive = 0, lastReceive = 0, queue = 0, stalls = 0;
  Tick lastProgress = 0;
  bool crossedLink = false;
  unsigned address = 0, counter = 0;
  std::string finalWaits;
  std::vector<unsigned> route;
  std::map<std::pair<unsigned, unsigned>, Tick> forwarded;
  std::vector<std::array<std::uint64_t, 8>> payload;
};
struct LinkStats {
  Tick flits = 0, bytes = 0, arbitration = 0, blocked = 0;
};

ProgramWord readWord(unsigned pc, unsigned groups) {
  std::uint64_t op, reg, lo, hi, x, y, addr, size, counter, spr, mask, target,
      latency, fromSram, src, slot;
  if (!(std::cin >> op >> reg >> lo >> hi >> x >> y >> addr >> size >>
        counter >> spr >> mask >> target >> latency >> fromSram >> src >> slot))
    throw std::runtime_error("incomplete program word");
  return {Bits<1>(1),
          Bits<5>(pc),
          {Bits<4>(op), Bits<3>(reg), Bits<128>{lo, hi}, Bits<3>(x), Bits<3>(y),
           Bits<27>(addr), Bits<11>(size), Bits<2>(counter), Bits<2>(spr),
           Bits<4>(mask), Bits<5>(target), Bits<8>(latency), Bits<1>(fromSram),
           Bits<27>(src), Bits<3>(slot)},
          Bits<8>(groups)};
}
void reportNode(unsigned id, const NodeState &node) {
  std::cout << "N " << id << ' ' << node.pc.value() << ' '
            << node.halted.value();
  for (const auto &count : node.counts.elements)
    std::cout << ' ' << count.value();
  for (const auto &reg : node.regs.elements)
    std::cout << ' ' << reg.word(0) << ' ' << reg.word(1);
  std::cout << ' ' << (node.pending.toBool() || node.network.occupied.toBool())
            << '\n';
}
auto level(bool high) { return wire<Bits<1>>::known(Bits<1>(high)); }
} // namespace

int main() try {
  Tick replay, flitBytes, depth, hop, inject, eject, policy, limit, count,
      trace;
  if (!(std::cin >> replay >> flitBytes >> depth >> hop >> inject >> eject >>
        policy >> limit >> count >> trace) ||
      replay > 1 || !flitBytes || flitBytes > 64 || !depth || depth > 8 ||
      !hop || hop > 255 || !inject || inject > 255 || !eject || eject > 255 ||
      policy > 2 || !limit ||
      limit > std::numeric_limits<Tick>::max() -
                  std::numeric_limits<std::uint32_t>::max() ||
      !count || count > std::numeric_limits<std::uint32_t>::max() ||
      (!replay && count > 32) || trace > 1)
    throw std::runtime_error("invalid mesh configuration");

  std::map<unsigned, Transfer> transfers;
  std::array<std::vector<unsigned>, Nodes> sources;
  std::array<std::size_t, Nodes> cursor{};
  std::array<unsigned, Nodes> groups{};
  if (replay) {
    for (unsigned id = 0; id < count; ++id) {
      auto &t = transfers[id];
      if (!(std::cin >> t.src >> t.dst >> t.start >> t.bytes >> t.interval) ||
          t.src >= Nodes || t.dst >= Nodes || !t.bytes || !t.interval ||
          t.bytes > std::numeric_limits<std::uint32_t>::max() ||
          t.interval > std::numeric_limits<std::uint32_t>::max())
        throw std::runtime_error("invalid transfer " + std::to_string(id));
      t.flits = (t.bytes + flitBytes - 1) / flitBytes;
      t.route.push_back(t.src);
      sources[t.src].push_back(id);
    }
    for (auto &source : sources)
      std::sort(source.begin(), source.end(), [&](unsigned a, unsigned b) {
        return std::tie(transfers[a].start, a) <
               std::tie(transfers[b].start, b);
      });
  } else {
    for (auto &mask : groups)
      if (!(std::cin >> mask) || mask > 255)
        throw std::runtime_error("invalid BSP membership");
  }

  std::map<std::pair<unsigned, unsigned>, LinkStats> links;
  for (unsigned node = 0; node < Nodes; ++node) {
    if (node % Cols + 1 < Cols) {
      links[{node, node + 1}];
      links[{node + 1, node}];
    }
    if (node + Cols < Nodes) {
      links[{node, node + Cols}];
      links[{node + Cols, node}];
    }
  }

  pyc_dut dut;
  pyc_dut::Inputs pins{};
  pins.cfg =
      wire<Config>::known({Bits<7>(flitBytes), Bits<4>(depth), Bits<8>(hop),
                           Bits<8>(inject), Bits<8>(eject), Bits<2>(policy)});
  const std::array inputs{
      &pins.p0,  &pins.p1,  &pins.p2,  &pins.p3,  &pins.p4,  &pins.p5,
      &pins.p6,  &pins.p7,  &pins.p8,
#ifdef WSE_MESH_5X8
      &pins.p9,  &pins.p10, &pins.p11, &pins.p12, &pins.p13, &pins.p14,
      &pins.p15, &pins.p16, &pins.p17, &pins.p18, &pins.p19, &pins.p20,
      &pins.p21, &pins.p22, &pins.p23, &pins.p24, &pins.p25, &pins.p26,
      &pins.p27, &pins.p28, &pins.p29, &pins.p30, &pins.p31, &pins.p32,
      &pins.p33, &pins.p34, &pins.p35, &pins.p36, &pins.p37, &pins.p38,
      &pins.p39,
#endif
  };
  for (auto input : inputs)
    *input = wire<Stimulus>::known({{}, {}, Bits<1>(replay)});
  dut.system().Build();
  dut.system().Reset();
  auto tick = [&] {
    for (bool high : {false, true}) {
      pins.pyc_7079635f636c6b = level(high);
      dut.drive(pins);
      if (dut.system().Step() != gfsim::SimStepResult::Running)
        throw std::runtime_error(
            "mesh simulation failed: " +
            std::string(dut.system().failureInfo().message));
    }
    return dut.sample();
  };
  pins.pyc_7079635f727374 = level(true);
  tick();
  pins.pyc_7079635f727374 = level(false);
  if (!replay)
    for (unsigned pc = 0; pc < count; ++pc) {
      for (unsigned i = 0; i < Nodes; ++i)
        *inputs[i] =
            wire<Stimulus>::known({readWord(pc, groups[i]), {}, Bits<1>(0)});
      tick();
    }

  Tick totalArbitration = 0, totalBlocked = 0, lastReceive = 0;
  unsigned completed = 0;
  std::array<std::array<Tick, 4>, Nodes> previousCounts{};
  std::array<bool, Nodes> previousHalt{};
  auto event = [&](Tick cycle, const char *kind, unsigned node, unsigned other,
                   unsigned id, Tick seq) {
    if (trace)
      std::cout << "E " << cycle << ' ' << kind << ' ' << node << ' ' << other
                << ' ' << id << ' ' << seq << '\n';
  };
  auto coreEvent = [&](Tick cycle, const char *kind, unsigned node, Tick detail,
                       Tick value) {
    if (trace)
      std::cout << "C " << cycle << ' ' << kind << ' ' << node << ' ' << detail
                << ' ' << value << '\n';
  };
  if (replay)
    for (const auto &[id, t] : transfers)
      event(t.start, "request", t.src, t.dst, id, 0);

  auto identify = [&](const Flit &f) -> Transfer & {
    const auto id = f.transfer.value();
    const auto found = transfers.find(id);
    if (found == transfers.end())
      throw std::runtime_error("unknown transfer ID in Flit");
    auto &t = found->second;
    const Tick seq = f.seq.value();
    const Tick size =
        std::min(flitBytes, t.bytes - std::min(t.bytes, seq * flitBytes));
    if (dense(f.src.value()) != t.src || dense(f.dst.value()) != t.dst ||
        seq >= t.flits || f.size.value() != size ||
        f.last.toBool() != (seq + 1 == t.flits))
      throw std::runtime_error("incorrect Flit metadata for transfer " +
                               std::to_string(id));
    return t;
  };
  auto reportTraffic = [&](Tick cycles, bool complete) {
    for (const auto &[id, t] : transfers) {
      if (complete || t.received == t.flits) {
        if (t.sent != t.flits || t.received != t.flits ||
            t.sentBytes != t.bytes || t.receivedBytes != t.bytes)
          throw std::runtime_error("incomplete transfer " + std::to_string(id));
        for (const auto &[edge, flits] : t.forwarded)
          if (flits != t.flits)
            throw std::runtime_error("incomplete link traversal for transfer " +
                                     std::to_string(id));
      }
      std::cout << "T " << id << ' ';
      if (t.sent)
        std::cout << t.firstInject << ' ' << t.lastInject;
      else
        std::cout << "-1 -1";
      std::cout << ' ';
      if (t.crossedLink)
        std::cout << t.firstLink;
      else
        std::cout << -1;
      std::cout << ' ';
      if (t.received)
        std::cout << t.firstReceive << ' ' << t.lastReceive;
      else
        std::cout << "-1 -1";
      std::cout << ' ' << t.sent << ' ' << t.received << ' ' << t.queue << ' '
                << t.stalls << ' ' << t.sentBytes << ' ' << t.receivedBytes;
      for (unsigned node : t.route)
        std::cout << ' ' << node;
      std::cout << '\n';
    }
    for (const auto &[edge, link] : links)
      std::cout << "L " << edge.first << ' ' << edge.second << ' ' << link.flits
                << ' ' << link.bytes << ' ' << link.arbitration << ' '
                << link.blocked << '\n';
    std::cout << "S " << cycles << ' ' << totalArbitration << ' '
              << totalBlocked << '\n';
  };

  // Replay checks one extra committed empty sample, outside its measured
  // interval.
  for (Tick now = 0; now < limit || (replay && completed == count); ++now) {
    const bool draining = replay && completed == count;
    for (unsigned node = 0; node < Nodes; ++node) {
      Command command{};
      if (replay && cursor[node] != sources[node].size()) {
        const unsigned id = sources[node][cursor[node]];
        const auto &t = transfers.at(id);
        command = {
            Bits<1>(1),        Bits<32>(id),      Bits<6>(physical(t.dst)),
            Bits<64>(t.start), Bits<32>(t.bytes), Bits<32>(t.interval)};
      }
      *inputs[node] = wire<Stimulus>::known({{}, command, Bits<1>(replay)});
    }
    const auto out = tick();
    const std::array nodes{
        &out.result_0,  &out.result_1,  &out.result_2,  &out.result_3,
        &out.result_4,  &out.result_5,  &out.result_6,  &out.result_7,
        &out.result_8,
#ifdef WSE_MESH_5X8
        &out.result_9,  &out.result_10, &out.result_11, &out.result_12,
        &out.result_13, &out.result_14, &out.result_15, &out.result_16,
        &out.result_17, &out.result_18, &out.result_19, &out.result_20,
        &out.result_21, &out.result_22, &out.result_23, &out.result_24,
        &out.result_25, &out.result_26, &out.result_27, &out.result_28,
        &out.result_29, &out.result_30, &out.result_31, &out.result_32,
        &out.result_33, &out.result_34, &out.result_35, &out.result_36,
        &out.result_37, &out.result_38, &out.result_39,
#endif
    };
    bool allHalted = true;
    unsigned pending = 0;
    for (unsigned node = 0; node < Nodes; ++node) {
      if (!nodes[node]->isFullyKnown())
        throw std::runtime_error("unknown node state");
      const auto state = nodes[node]->value();
      const auto &observation = state.network;
      allHalted &= state.halted.toBool();
      pending += state.pending.toBool() || observation.occupied.toBool();
      if (!replay) {
        // The newest committed TX slot can still be waiting behind its
        // predecessor when every core halts. Count it from its release.
        const auto &latest = state.latest;
        const auto &offer = observation.offered;
        if (latest.valid.toBool() && latest.start.value() == now) {
          const unsigned id = latest.transfer.value();
          auto [where, inserted] = transfers.try_emplace(id);
          if (!inserted || (id & 63) != physical(node) ||
              !latest.length.value())
            throw std::runtime_error("invalid or reused TX transfer ID");
          auto &t = where->second;
          t.src = node;
          t.dst = dense(latest.dst.value());
          t.start = now;
          t.bytes = latest.length.value();
          t.interval = latest.interval.value();
          t.flits = (t.bytes + flitBytes - 1) / flitBytes;
          t.route.push_back(node);
          std::cout << "D " << id << ' ' << t.src << ' ' << t.dst << ' '
                    << t.start << ' ' << t.bytes << '\n';
          event(now, "request", t.src, t.dst, id, 0);
        }
        if (offer.valid.toBool()) {
          const auto &t = transfers.at(offer.transfer.value());
          if (t.src != node || t.dst != dense(offer.dst.value()) ||
              t.bytes != offer.length.value() || t.start != offer.start.value())
            throw std::runtime_error(
                "source descriptor changed before tail acceptance");
          if (offer.transfer.value() != latest.transfer.value())
            ++transfers.at(latest.transfer.value()).queue;
        }
        if (state.halted.toBool()) {
          if (!previousHalt[node])
            coreEvent(now, "halt", node, state.pc.value(), 0);
        } else {
          const auto op = state.opcode.value();
          const char *kind = op == 7    ? "wait"
                             : op == 8  ? "wait_any"
                             : op == 12 ? "bsp"
                                        : "pc";
          coreEvent(now, kind, node, state.pc.value(), op);
        }
        previousHalt[node] = state.halted.toBool();
        for (unsigned counter = 0; counter < 4; ++counter) {
          const Tick value = state.counts.elements[counter].value();
          if (value != previousCounts[node][counter]) {
            coreEvent(now, "notify", node, counter, value);
            previousCounts[node][counter] = value;
          }
        }
      }
      const auto &receipt = observation.completed;
      bool tailReceived = false;
      if (draining && pending)
        throw std::runtime_error(
            "network occupied after every transfer completed");
      const auto &injected = observation.injected;
      const bool accepted = injected.valid.toBool(),
                 stalled = observation.stall.toBool();
      if (accepted && stalled)
        throw std::runtime_error("source both injected and stalled");
      if (accepted) {
        const auto f = injected.flit;
        auto &t = identify(f);
        if (draining || t.src != node || now < t.start ||
            f.seq.value() != t.sent ||
            (t.sent && now - t.lastInject < std::max(t.interval, inject)) ||
            (replay && (cursor[node] == sources[node].size() ||
                        sources[node][cursor[node]] != f.transfer.value())))
          throw std::runtime_error("invalid injection for transfer " +
                                   std::to_string(f.transfer.value()));
        if (!t.sent) {
          t.firstInject = now;
          t.address = f.addr.value();
          t.counter = f.counter.value();
        }
        t.lastInject = t.lastProgress = now;
        ++t.sent;
        t.sentBytes += f.size.value();
        if (!replay) {
          std::array<std::uint64_t, 8> data{};
          for (unsigned word = 0; word < data.size(); ++word)
            data[word] = f.data.word(word);
          t.payload.push_back(data);
        }
        event(now, "inject", node, node, f.transfer.value(), f.seq.value());
        if (replay && f.last.toBool()) {
          ++cursor[node];
          if (cursor[node] != sources[node].size()) {
            auto &next = transfers.at(sources[node][cursor[node]]);
            next.queue = now + 1 > next.start ? now + 1 - next.start : 0;
          }
        }
      }
      if (stalled) {
        const unsigned id = observation.offered.transfer.value();
        auto &t = transfers.at(id);
        ++t.stalls;
        if (now + 1 == limit)
          t.finalWaits += " injection blocked at " + std::to_string(node) +
                          " seq " + std::to_string(t.sent);
        event(now, "stall", node, node, id, t.sent);
      }
      const std::array movements{observation.injection, observation.north,
                                 observation.east, observation.south,
                                 observation.west};
      for (const auto &movement : movements) {
        const unsigned output = movement.direction.value();
        if (!output)
          continue;
        const auto f = movement.flit;
        auto &t = identify(f);
        const auto id = f.transfer.value();
        const Tick seq = f.seq.value();
        const unsigned other = neighbor(node, output);
        const bool sent = movement.sent.toBool(),
                   blocked = movement.blocked.toBool();
        if (draining || (sent && blocked))
          throw std::runtime_error("invalid movement for transfer " +
                                   std::to_string(id));
        LinkStats *link = output == 5 ? nullptr : &links.at({node, other});
        if (!sent) {
          if (blocked) {
            ++totalBlocked;
            if (link)
              ++link->blocked;
          } else {
            ++totalArbitration;
            if (link)
              ++link->arbitration;
          }
          if (now + 1 == limit)
            t.finalWaits +=
                std::string(blocked ? " blocked " : " arbitration ") +
                std::to_string(node) + "->" + std::to_string(other) + " seq " +
                std::to_string(seq);
          event(now, blocked ? "blocked" : "arbitration", node, other, id, seq);
          continue;
        }
        if (seq >= t.sent)
          throw std::runtime_error("movement before injection for transfer " +
                                   std::to_string(id));
        if (!replay) {
          if (!seq &&
              (f.addr.value() != t.address || f.counter.value() != t.counter))
            throw std::runtime_error(
                "Flit destination metadata changed in transfer " +
                std::to_string(id));
          const auto &expected = t.payload.at(seq);
          for (unsigned byte = 0; byte < f.size.value(); ++byte)
            if (((expected[byte / 8] >> (8 * (byte % 8))) & 255) !=
                ((f.data.word(byte / 8) >> (8 * (byte % 8))) & 255))
              throw std::runtime_error("Flit data changed in transfer " +
                                       std::to_string(id));
        }
        t.lastProgress = now;
        if (output == 5) {
          if (other != t.dst || seq != t.received || t.route.back() != t.dst)
            throw std::runtime_error("incorrect reception for transfer " +
                                     std::to_string(id));
          if (!t.received)
            t.firstReceive = now;
          ++t.received;
          t.receivedBytes += f.size.value();
          t.lastReceive = lastReceive = now;
          if (f.last.toBool()) {
            if (tailReceived || !receipt.valid.toBool() ||
                receipt.transfer.value() != id ||
                receipt.length.value() != t.bytes)
              throw std::runtime_error("incorrect reassembly for transfer " +
                                       std::to_string(id));
            tailReceived = true;
            ++completed;
          }
          event(now, "receive", node, other, id, seq);
        } else {
          if (t.forwarded[{node, other}]++ != seq)
            throw std::runtime_error(
                "duplicate or reordered link Flit for transfer " +
                std::to_string(id));
          if (!seq) {
            if (t.route.back() != node)
              throw std::runtime_error("discontinuous path for transfer " +
                                       std::to_string(id));
            t.route.push_back(other);
          }
          if (!t.crossedLink) {
            t.firstLink = now;
            t.crossedLink = true;
          }
          ++link->flits;
          link->bytes += f.size.value();
          event(now, "link", node, other, id, seq);
        }
      }
      if (receipt.valid.toBool() != tailReceived)
        throw std::runtime_error("completion without an accepted tail");
    }
    if (draining || (!replay && allHalted)) {
      reportTraffic(replay ? lastReceive + 1 : now + 1, replay);
      if (!replay) {
        for (unsigned node = 0; node < Nodes; ++node)
          reportNode(node, nodes[node]->value());
        std::cout << "K " << count << ' ' << now + 1 << ' ' << pending << '\n';
      }
      return 0;
    }
    if (now + 1 == limit) {
      std::cerr << "timeout after " << limit << " cycles\n";
      for (const auto &[id, t] : transfers) {
        if (t.received == t.flits)
          continue;
        std::cerr << "transfer " << id << " sent " << t.sent << " received "
                  << t.received << '/' << t.flits;
        if (t.sent)
          std::cerr << " last progress " << t.lastProgress;
        if (!t.finalWaits.empty())
          std::cerr << t.finalWaits;
        else if (t.start >= limit)
          std::cerr << " release at " << t.start;
        else if (!t.sent)
          std::cerr << " awaiting source " << t.src;
        else
          std::cerr << " no blocked head on final cycle";
        std::cerr << '\n';
      }
      if (!replay) {
        unsigned waiting = 0;
        for (auto node : nodes)
          waiting |= node->value().bsp_ready.value();
        for (unsigned node = 0; node < Nodes; ++node) {
          const auto state = nodes[node]->value();
          if (!state.halted.toBool())
            std::cerr << "node " << node << " PC " << state.pc.value()
                      << " opcode " << state.opcode.value() << '\n';
          const auto missing =
              waiting & groups[node] & ~state.bsp_ready.value();
          for (unsigned slot = 0; slot < 8; ++slot)
            if (missing & (1u << slot))
              std::cerr << "BSP slot " << slot << " waiting for mesh node "
                        << node << '\n';
        }
      }
    }
  }
  return 1;
} catch (const std::exception &error) {
  std::cerr << error.what() << '\n';
  return 1;
}
