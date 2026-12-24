// Runtime topology, timed source drivers and observations for the generated
// stations.
#include "pycircuit_system.hpp"

#include <array>
#include <cstdint>
#include <deque>
#include <functional>
#include <iostream>
#include <queue>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using gfsim::Bits;
using gfsim::wire;
using wse::model::flit::Credits;
using wse::model::flit::Port;
using wse::model::flit::Position;
using Tick = std::uint64_t;
using Request = std::pair<Tick, unsigned>; // next eligible cycle, input index
using Source =
    std::priority_queue<Request, std::vector<Request>, std::greater<>>;

template <class T> T read(const wire<T> &signal) {
  if (!signal.isFullyKnown())
    throw std::runtime_error("unknown NoC signal");
  return signal.value();
}

struct Transfer {
  unsigned src, dst, start, count, interval;
  unsigned sent = 0, received = 0, stalls = 0;
  Tick first = 0, last = 0, arrival = 0;
  std::vector<unsigned> route;

  void report() const {
    std::cout << first << ' ' << last << ' ' << arrival << ' ' << sent << ' '
              << received << ' ' << stalls;
    for (unsigned node : route)
      std::cout << ' ' << node;
    std::cout << '\n';
  }
};

// North, east, south, west. All stations share one check/commit boundary.
struct Network : gfsim::SimSystem {
  std::deque<pyc_root> nodes;
  std::vector<std::array<unsigned, 4>> neighbors;

  bool Precheck() noexcept override { return true; }

  void sample(bool high, bool reset = false) {
    for (auto &n : nodes) {
      n.pyc_7079635f636c6b = wire<Bits<1>>::known(Bits<1>(high));
      n.pyc_7079635f727374 = wire<Bits<1>>::known(Bits<1>(reset));
    }
    if (Step() != gfsim::SimStepResult::Running)
      throw std::runtime_error("NoC step failed: " +
                               std::string(failureInfo().message));
  }

  Network(unsigned rows, unsigned cols) {
    for (unsigned i = 0; i < rows * cols; ++i) {
      unsigned x = i % cols, y = i / cols;
      neighbors.push_back(
          {((y + rows - 1) % rows) * cols + x, y * cols + (x + 1) % cols,
           ((y + 1) % rows) * cols + x, y * cols + (x + cols - 1) % cols});
      auto &n = nodes.emplace_back("station_" + std::to_string(i));
      if (!AddModule(n))
        throw std::runtime_error("cannot attach station");
      n.pos = wire<Position>::known(
          {Bits<8>(x), Bits<8>(y), Bits<8>(cols), Bits<8>(rows)});
      n.downstream = wire<Credits>::known({});
      n.inject = n.north = n.east = n.south = n.west = wire<Port>::known({});
    }
    Build();
    Reset();
    sample(false, true);
    sample(true, true);
  }

  // Two low samples settle the current credits, then the crossbars. Only
  // the high sample captures flits in the neighboring one-cycle FIFOs.
  void tick() {
    sample(false);
    for (unsigned i = 0; i < nodes.size(); ++i) {
      unsigned ready = 0, occupied = 0;
      for (unsigned d = 0; d < 4; ++d) {
        auto credits = read(nodes[neighbors[i][d]].result_6);
        ready |= ((credits.ready.value() >> (d ^ 2)) & 1) << d;
        occupied |= ((credits.occupied.value() >> (d ^ 2)) & 1) << d;
      }
      nodes[i].downstream =
          wire<Credits>::known({Bits<4>(ready), Bits<4>(occupied)});
    }
    sample(false);
    for (unsigned i = 0; i < nodes.size(); ++i) {
      const auto &[n, e, s, w] = neighbors[i];
      nodes[i].north = nodes[n].result_2;
      nodes[i].east = nodes[e].result_3;
      nodes[i].south = nodes[s].result_0;
      nodes[i].west = nodes[w].result_1;
    }
    sample(true);
  }
};
} // namespace

// ndf: implements=WSE-SPEC-008
int main() try {
  unsigned rows, cols, count, limit;
  if (!(std::cin >> rows >> cols >> count >> limit) || !rows || !cols ||
      rows > 255 || cols > 255 || !count || !limit)
    throw std::runtime_error("invalid NoC replay parameters");

  std::vector<Transfer> transfers(count);
  std::vector<Source> sources(rows * cols);
  for (unsigned i = 0; i < count; ++i) {
    auto &t = transfers[i];
    if (!(std::cin >> t.src >> t.dst >> t.start >> t.count >> t.interval) ||
        t.src >= sources.size() || t.dst >= sources.size() || !t.count ||
        !t.interval)
      throw std::runtime_error("invalid transfer");
    sources[t.src].emplace(t.start, i);
    t.route.push_back(t.src);
  }

  Network net(rows, cols);
  unsigned remaining = count;
  for (Tick now = 0; now < limit; ++now) {
    for (unsigned i = 0; i < sources.size(); ++i) {
      auto &q = sources[i];
      Port offer{};
      if (!q.empty() && q.top().first <= now) {
        unsigned id = q.top().second;
        const auto &t = transfers[id];
        offer = {Bits<1>(1),
                 {Bits<32>(id), Bits<32>(t.sent), Bits<8>(t.dst % cols),
                  Bits<8>(t.dst / cols)}};
      }
      net.nodes[i].inject = wire<Port>::known(offer);
    }
    net.tick();

    for (unsigned i = 0; i < sources.size(); ++i) {
      auto &n = net.nodes[i];
      auto &q = sources[i];
      if (!q.empty() && q.top().first <= now) {
        const unsigned id = q.top().second;
        auto &t = transfers[id];
        if (read(n.result_5).toBool()) {
          q.pop();
          if (!t.sent)
            t.first = now;
          t.last = now;
          if (++t.sent < t.count)
            q.emplace(now + t.interval, id);
        } else {
          ++t.stalls;
        }
      }

      // Follow the leading flit through the actual output ports.
      const std::array ports{&n.result_0, &n.result_1, &n.result_2,
                             &n.result_3};
      for (unsigned d = 0; d < ports.size(); ++d) {
        auto out = read(*ports[d]);
        if (out.valid.toBool() && out.flit.seq.value() == 0) {
          auto &route = transfers.at(out.flit.transfer.value()).route;
          if (route.back() != i || route.size() >= sources.size())
            throw std::runtime_error("invalid NoC path");
          route.push_back(net.neighbors[i][d]);
        }
      }
      auto sink = read(n.result_4);
      if (sink.valid.toBool()) {
        auto &t = transfers.at(sink.flit.transfer.value());
        if (i != t.dst || t.received >= t.sent ||
            sink.flit.seq.value() != t.received)
          throw std::runtime_error("misrouted, duplicate or out-of-order flit");
        t.arrival = now;
        if (++t.received == t.count)
          --remaining;
      }
    }
    if (!remaining) {
      net.sample(false);
      for (const auto &n : net.nodes)
        if (read(n.result_6).occupied.value())
          throw std::runtime_error("flits remain after final delivery");
      for (const auto &t : transfers)
        t.report();
      return 0;
    }
  }
  std::cerr << "NoC timeout after " << limit << " cycles with " << remaining
            << " unfinished transfers\n";
  return 1;
} catch (const std::exception &error) {
  std::cerr << error.what() << '\n';
  return 1;
}
