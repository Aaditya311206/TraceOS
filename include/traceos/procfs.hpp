#pragma once

#include <cstdint>
#include <filesystem>
#include <map>
#include <optional>
#include <string>
#include <string_view>

namespace traceos {

using Counter = std::optional<std::uint64_t>;

struct TaskStat {
    std::string name;
    char state{};
    std::uint64_t start_ticks{};
    std::uint64_t cpu_ticks{};
    std::uint64_t virtual_bytes{};
    std::int64_t rss_pages{};
    std::uint64_t thread_count{};
};

struct TaskSample {
    TaskStat stat;
    Counter rss_bytes;
    Counter voluntary_switches;
    Counter involuntary_switches;
    Counter runtime_ns;
    Counter runnable_wait_ns;
    Counter read_bytes;
    Counter write_bytes;
};

enum class TargetState { sampled, missing, unreadable, replaced };

struct ProcessSample {
    TargetState state{TargetState::unreadable};
    TaskSample process;
    std::map<int, TaskSample> threads;
    bool thread_scan_complete{true};
};

inline constexpr std::size_t max_threads_per_process = 4096;

std::optional<TaskStat> parse_stat(std::string_view line);
Counter named_counter(std::string_view text, std::string_view label);

class Procfs {
public:
    explicit Procfs(std::filesystem::path root = "/proc");
    [[nodiscard]] std::optional<TaskStat> identity(int pid) const;
    [[nodiscard]] ProcessSample sample(int pid, std::uint64_t start_ticks) const;
    [[nodiscard]] bool scheduler_stats_enabled() const { return scheduler_stats_enabled_; }
    [[nodiscard]] long ticks_per_second() const { return ticks_per_second_; }
    [[nodiscard]] long page_size() const { return page_size_; }

private:
    std::filesystem::path root_;
    long ticks_per_second_;
    long page_size_;
    bool scheduler_stats_enabled_;
};

}
