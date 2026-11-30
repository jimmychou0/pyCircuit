#ifndef GFSIM_WORKEXECUTOR_H
#define GFSIM_WORKEXECUTOR_H

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <initializer_list>
#include <limits>
#include <map>
#include <mutex>
#include <span>
#include <stdexcept>
#include <thread>
#include <vector>

namespace gfsim {

struct WorkItem {
  void *instance;
  void (*work)(void *);
};

// Tasks and their instances are borrowed and must remain valid until run
// returns. No hardware ownership is transferred.
class WorkExecutor {
public:
  explicit WorkExecutor(std::size_t workers = 1) : workers_(workers) {
    if (workers == 0)
      throw std::invalid_argument("WorkExecutor workers must be positive");
    if (workers == 1)
      return;
    try {
      threads_.reserve(workers);
      for (std::size_t i = 0; i < workers; ++i)
        threads_.emplace_back([this] { workerLoop(); });
    } catch (...) {
      stopAndJoin();
      throw;
    }
  }

  ~WorkExecutor() {
    std::lock_guard runLock(runMutex_);
    stopAndJoin();
  }

  WorkExecutor(const WorkExecutor &) = delete;
  WorkExecutor &operator=(const WorkExecutor &) = delete;
  WorkExecutor(WorkExecutor &&) = delete;
  WorkExecutor &operator=(WorkExecutor &&) = delete;

  std::size_t workers() const noexcept { return workers_; }
  bool isWorkerThread() const noexcept {
    const auto id = std::this_thread::get_id();
    return std::any_of(threads_.begin(), threads_.end(),
                       [&](const auto &thread) { return thread.get_id() == id; });
  }

  void run(std::span<const WorkItem> items) {
    validate(items);
    if (items.empty())
      return;

    // A delegated subtree can borrow this same pool. Joining a nested batch
    // from a pool worker would consume a worker waiting for itself. Use IDs
    // owned by the pool so this also works across shared-library boundaries.
    if (isWorkerThread()) {
      runSerial(items);
      return;
    }
    std::unique_lock runLock(runMutex_);
    if (workers_ == 1) {
      runSerial(items);
      return;
    }

    {
      std::unique_lock lock(mutex_);
      errors_.assign(items.size(), {});
      items_ = items;
      next_ = 0;
      pending_ = items.size();
      workReady_.notify_all();
      complete_.wait(lock, [this] { return pending_ == 0; });
      items_ = {};
    }
    const auto first = std::find_if(errors_.begin(), errors_.end(),
                                    [](const auto &error) { return bool(error); });
    if (first != errors_.end()) {
      auto error = *first;
      // Failed callbacks can own plugin code and data. Release the batch's
      // exceptions before control returns to the caller.
      std::vector<std::exception_ptr> finished;
      finished.swap(errors_);
      runLock.unlock();
      std::rethrow_exception(error);
    }
  }

  static void runInline(std::span<const WorkItem> items) {
    validate(items);
    runSerial(items);
  }

  // Only called at generated model construction. A unit is a pass over
  // a 64-bit word. Use zero for an operation without a work estimate.
  static constexpr std::size_t wordWork(std::size_t lanes, std::size_t width) {
    const std::size_t words = width / 64 + (width % 64 != 0);
    const auto limit = std::numeric_limits<std::size_t>::max();
    return words && lanes > limit / words ? limit : lanes * words;
  }

  static constexpr std::size_t
  totalWork(std::initializer_list<std::size_t> estimates) {
    const auto limit = std::numeric_limits<std::size_t>::max();
    std::size_t result = 0;
    for (std::size_t estimate : estimates)
      result += std::min(estimate, limit - result);
    return result;
  }

  // Charge additional caller-side preparation and input copies before
  // comparing the expected savings against the measured dispatch cost.
  bool shouldDispatch(std::span<const std::size_t> estimates,
                      std::size_t coordinatorWords = 0) {
    const std::size_t width = estimates.size();
    if (width < 2 || workers_ == 1 || isWorkerThread())
      return false;
    long double total = 0;
    std::size_t largest = 0;
    for (std::size_t work : estimates) {
      total += work;
      largest = std::max(largest, work);
    }
    if (total == largest)
      return false;
    const auto active = std::min(workers_, width);
    // List scheduling on active workers costs at most total/active plus
    // (1 - 1/active) times the largest task, before dispatch and join.
    const long double saved = (total - largest) * (active - 1) / active;
    if (saved <= coordinatorWords)
      return false;
    std::lock_guard lock(calibrationMutex_);
    if (nsPerWord_ == 0)
      nsPerWord_ = measureWordWork();
    auto slot = dispatchNs_.find(width);
    if (slot == dispatchNs_.end()) {
      const double cost = measureDispatch(width);
      slot = dispatchNs_.emplace(width, cost).first;
    }
    return (saved - coordinatorWords) * nsPerWord_ > slot->second;
  }

private:
  using Clock = std::chrono::steady_clock;
  static double nanoseconds(Clock::duration elapsed) {
    return std::chrono::duration<double, std::nano>(elapsed).count();
  }

  static double measureWordWork() {
    // A dependent native word loop is a small representative datapath.
    // The observable sink prevents the compiler from deleting the trial.
    constexpr unsigned iterations = 4096;
    double fastest = std::numeric_limits<double>::infinity();
    for (unsigned trial = 0; trial < 4; ++trial) {
      const auto start = Clock::now();
      std::uint64_t word = start.time_since_epoch().count();
      for (unsigned i = 0; i < iterations; ++i)
        word = std::rotl(word ^ 0x778ce194b5af230dULL, 7) + i;
      [[maybe_unused]] volatile std::uint64_t sink = word;
      fastest = std::min(fastest,
                         nanoseconds(Clock::now() - start) / iterations);
    }
    return fastest;
  }

  double measureDispatch(std::size_t width) {
    const std::vector<WorkItem> tasks(width, {nullptr, +[](void *) {}});
    for (unsigned warmup = 0; warmup < 3; ++warmup)
      run(tasks);
    std::array<double, 7> samples;
    for (auto &sample : samples) {
      const auto start = Clock::now();
      run(tasks);
      sample = nanoseconds(Clock::now() - start);
    }
    std::sort(samples.begin(), samples.end());
    // Give the estimate one observed interquartile range of headroom.
    return samples[3] + (samples[5] - samples[1]);
  }

  static void validate(std::span<const WorkItem> items) {
    for (const WorkItem &item : items)
      if (!item.work)
        throw std::invalid_argument("WorkExecutor task needs a Work callback");
  }

  static void runSerial(std::span<const WorkItem> items) {
    std::exception_ptr first;
    for (const WorkItem &item : items) {
      try {
        item.work(item.instance);
      } catch (...) {
        if (!first)
          first = std::current_exception();
      }
    }
    if (first)
      std::rethrow_exception(first);
  }

  void workerLoop() {
    std::unique_lock lock(mutex_);
    while (true) {
      workReady_.wait(lock, [this] { return stop_ || next_ < items_.size(); });
      if (stop_)
        return;
      const std::size_t index = next_++;
      const WorkItem item = items_[index];
      lock.unlock();
      std::exception_ptr error;
      try {
        item.work(item.instance);
      } catch (...) {
        error = std::current_exception();
      }
      lock.lock();
      errors_[index] = error;
      if (--pending_ == 0)
        complete_.notify_one();
    }
  }

  void stopAndJoin() noexcept {
    {
      std::lock_guard lock(mutex_);
      stop_ = true;
    }
    workReady_.notify_all();
    for (auto &thread : threads_)
      if (thread.joinable())
        thread.join();
  }

  const std::size_t workers_;
  std::vector<std::thread> threads_;
  // A serial executor also permits nested submissions on its caller thread.
  std::recursive_mutex runMutex_;
  std::mutex mutex_;
  std::condition_variable workReady_;
  std::condition_variable complete_;
  std::span<const WorkItem> items_;
  std::vector<std::exception_ptr> errors_;
  std::size_t next_ = 0;
  std::size_t pending_ = 0;
  bool stop_ = false;
  std::mutex calibrationMutex_;
  std::map<std::size_t, double> dispatchNs_;
  double nsPerWord_ = 0;
};

} // namespace gfsim

#endif // GFSIM_WORKEXECUTOR_H
