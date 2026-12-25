// Runtime stimulus and observations for the generated 40-node Flit mesh.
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
using Tick = std::uint64_t;
constexpr unsigned Nodes = 40;

unsigned neighbor(unsigned node, unsigned output) {
  switch (output) {
  case 1:
    if (node >= 8)
      return node - 8;
    break;
  case 2:
    if (node % 8 != 7)
      return node + 1;
    break;
  case 3:
    if (node < 32)
      return node + 8;
    break;
  case 4:
    if (node % 8 != 0)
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
  std::string finalWaits;
  bool crossedLink = false;
  std::vector<unsigned> route;
  std::map<std::pair<unsigned, unsigned>, Tick> forwarded;
};

struct LinkStats {
  Tick flits = 0, bytes = 0, arbitration = 0, blocked = 0;
};

auto level(bool high) { return wire<Bits<1>>::known(Bits<1>(high)); }
} // namespace

int main() try {
  std::uint64_t flitBytes, depth, hop, inject, eject, policy, limit, count,
      trace;
  if (!(std::cin >> flitBytes >> depth >> hop >> inject >> eject >> policy >>
        limit >> count >> trace) ||
      !flitBytes || flitBytes > 64 || !depth || depth > 8 || !hop ||
      hop > 255 || !inject || inject > 255 || !eject || eject > 255 ||
      policy > 2 || !limit ||
      limit > std::numeric_limits<Tick>::max() -
                  std::numeric_limits<std::uint32_t>::max() ||
      !count || count > std::numeric_limits<std::uint32_t>::max() || trace > 1)
    throw std::runtime_error("invalid NoC configuration");

  std::vector<Transfer> transfers(count);
  std::array<std::vector<unsigned>, Nodes> sources;
  std::array<std::size_t, Nodes> cursor{};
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
      return std::tie(transfers[a].start, a) < std::tie(transfers[b].start, b);
    });

  std::map<std::pair<unsigned, unsigned>, LinkStats> links;
  for (unsigned node = 0; node < Nodes; ++node) {
    if (node % 8 != 7) {
      links[{node, node + 1}];
      links[{node + 1, node}];
    }
    if (node < 32) {
      links[{node, node + 8}];
      links[{node + 8, node}];
    }
  }

  pyc_dut dut;
  pyc_dut::Inputs pins{};
  pins.cfg =
      wire<Config>::known({Bits<7>(flitBytes), Bits<4>(depth), Bits<8>(hop),
                           Bits<8>(inject), Bits<8>(eject), Bits<2>(policy)});
  const std::array commands{
      &pins.p0,  &pins.p1,  &pins.p2,  &pins.p3,  &pins.p4,  &pins.p5,
      &pins.p6,  &pins.p7,  &pins.p8,  &pins.p9,  &pins.p10, &pins.p11,
      &pins.p12, &pins.p13, &pins.p14, &pins.p15, &pins.p16, &pins.p17,
      &pins.p18, &pins.p19, &pins.p20, &pins.p21, &pins.p22, &pins.p23,
      &pins.p24, &pins.p25, &pins.p26, &pins.p27, &pins.p28, &pins.p29,
      &pins.p30, &pins.p31, &pins.p32, &pins.p33, &pins.p34, &pins.p35,
      &pins.p36, &pins.p37, &pins.p38, &pins.p39};
  for (auto command : commands)
    *command = wire<Command>::known({});
  dut.system().Build();
  dut.system().Reset();
  auto tick = [&] {
    for (bool high : {false, true}) {
      pins.pyc_7079635f636c6b = level(high);
      dut.drive(pins);
      if (dut.system().Step() != gfsim::SimStepResult::Running)
        throw std::runtime_error(
            "NoC simulation failed: " +
            std::string(dut.system().failureInfo().message));
    }
    return dut.sample();
  };
  pins.pyc_7079635f727374 = level(true);
  tick();
  pins.pyc_7079635f727374 = level(false);

  Tick totalArbitration = 0, totalBlocked = 0, lastReceive = 0;
  unsigned completed = 0;
  auto event = [&](Tick cycle, const char *kind, unsigned node, unsigned other,
                   unsigned id, Tick seq) {
    if (trace)
      std::cout << "E " << cycle << ' ' << kind << ' ' << node << ' ' << other
                << ' ' << id << ' ' << seq << '\n';
  };
  // Scheduled releases are distinct from successful local injections.
  if (trace)
    for (unsigned id = 0; id < count; ++id) {
      const auto &t = transfers[id];
      event(t.start, "request", t.src, t.dst, id, 0);
    }
  auto identify = [&](const Flit &f) -> Transfer & {
    const auto id = f.transfer.value();
    if (id >= transfers.size())
      throw std::runtime_error("unknown transfer ID in Flit");
    auto &t = transfers[id];
    const Tick seq = f.seq.value();
    const Tick size =
        std::min(flitBytes, t.bytes - std::min(t.bytes, seq * flitBytes));
    if (f.src.value() != t.src || f.dst.value() != t.dst || seq >= t.flits ||
        f.size.value() != size || f.last.toBool() != (seq + 1 == t.flits))
      throw std::runtime_error("incorrect Flit metadata for transfer " +
                               std::to_string(id));
    return t;
  };

  // The extra sample after the final receive checks committed emptiness. It is
  // outside the measured interval and cannot extend the completion deadline.
  for (Tick now = 0; now < limit || completed == count; ++now) {
    const bool draining = completed == count;
    for (unsigned node = 0; node < Nodes; ++node) {
      Command command{};
      if (cursor[node] != sources[node].size()) {
        const unsigned id = sources[node][cursor[node]];
        const auto &t = transfers[id];
        command = {Bits<1>(1),        Bits<32>(id),      Bits<6>(t.dst),
                   Bits<64>(t.start), Bits<32>(t.bytes), Bits<32>(t.interval)};
      }
      *commands[node] = wire<Command>::known(command);
    }
    const auto out = tick();
    const std::array nodes{
        &out.result_0,  &out.result_1,  &out.result_2,  &out.result_3,
        &out.result_4,  &out.result_5,  &out.result_6,  &out.result_7,
        &out.result_8,  &out.result_9,  &out.result_10, &out.result_11,
        &out.result_12, &out.result_13, &out.result_14, &out.result_15,
        &out.result_16, &out.result_17, &out.result_18, &out.result_19,
        &out.result_20, &out.result_21, &out.result_22, &out.result_23,
        &out.result_24, &out.result_25, &out.result_26, &out.result_27,
        &out.result_28, &out.result_29, &out.result_30, &out.result_31,
        &out.result_32, &out.result_33, &out.result_34, &out.result_35,
        &out.result_36, &out.result_37, &out.result_38, &out.result_39};
    for (unsigned node = 0; node < Nodes; ++node) {
      if (!nodes[node]->isFullyKnown())
        throw std::runtime_error("unknown NoC observation");
      const auto observation = nodes[node]->value();
      const auto &receipt = observation.completed;
      bool tailReceived = false;
      if (draining && observation.occupied.toBool())
        throw std::runtime_error(
            "network still occupied after every transfer completed");
      const auto &injected = observation.injected;
      const bool accepted = injected.valid.toBool();
      const bool stalled = observation.stall.toBool();
      if (accepted && stalled)
        throw std::runtime_error("source both injected and stalled");
      if (accepted) {
        const auto f = injected.flit;
        auto &t = identify(f);
        if (draining || t.src != node || cursor[node] == sources[node].size() ||
            sources[node][cursor[node]] != f.transfer.value() ||
            now < t.start || f.seq.value() != t.sent ||
            (t.sent && now - t.lastInject < std::max(t.interval, inject)))
          throw std::runtime_error("invalid injection for transfer " +
                                   std::to_string(f.transfer.value()));
        if (!t.sent)
          t.firstInject = now;
        t.lastInject = t.lastProgress = now;
        ++t.sent;
        t.sentBytes += f.size.value();
        event(now, "inject", node, node, f.transfer.value(), f.seq.value());
        if (f.last.toBool()) {
          ++cursor[node];
          if (cursor[node] != sources[node].size()) {
            auto &next = transfers[sources[node][cursor[node]]];
            next.queue = now + 1 > next.start ? now + 1 - next.start : 0;
          }
        }
      }
      if (stalled) {
        if (cursor[node] == sources[node].size())
          throw std::runtime_error("source stall without a pending transfer");
        const unsigned id = sources[node][cursor[node]];
        ++transfers[id].stalls;
        if (now + 1 == limit)
          transfers[id].finalWaits += " injection blocked at " +
                                      std::to_string(node) + " seq " +
                                      std::to_string(transfers[id].sent);
        event(now, "stall", node, node, id, transfers[id].sent);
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
        const bool sent = movement.sent.toBool();
        const bool blocked = movement.blocked.toBool();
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
          // Several Flits of one transfer can wait at different routers
          // while another Flit makes progress in this same cycle.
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
    if (draining) {
      for (unsigned id = 0; id < transfers.size(); ++id) {
        const auto &t = transfers[id];
        if (t.sent != t.flits || t.received != t.flits ||
            t.sentBytes != t.bytes || t.receivedBytes != t.bytes)
          throw std::runtime_error("incomplete transfer " + std::to_string(id));
        for (const auto &[edge, flits] : t.forwarded)
          if (flits != t.flits)
            throw std::runtime_error("incomplete link traversal for transfer " +
                                     std::to_string(id));
        std::cout << "T " << id << ' ' << t.firstInject << ' ' << t.lastInject
                  << ' ';
        if (t.crossedLink)
          std::cout << t.firstLink;
        else
          std::cout << -1;
        std::cout << ' ' << t.firstReceive << ' ' << t.lastReceive << ' '
                  << t.sent << ' ' << t.received << ' ' << t.queue << ' '
                  << t.stalls << ' ' << t.sentBytes << ' ' << t.receivedBytes;
        for (unsigned node : t.route)
          std::cout << ' ' << node;
        std::cout << '\n';
      }
      for (const auto &[edge, link] : links)
        std::cout << "L " << edge.first << ' ' << edge.second << ' '
                  << link.flits << ' ' << link.bytes << ' ' << link.arbitration
                  << ' ' << link.blocked << '\n';
      std::cout << "S " << lastReceive + 1 << ' ' << totalArbitration << ' '
                << totalBlocked << '\n';
      return 0;
    }
  }
  std::cerr << "timeout after " << limit << " cycles\n";
  for (unsigned id = 0; id < transfers.size(); ++id) {
    const auto &t = transfers[id];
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
  return 1;
} catch (const std::exception &error) {
  std::cerr << error.what() << '\n';
  return 1;
}
