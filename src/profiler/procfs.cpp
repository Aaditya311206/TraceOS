#include "traceos/procfs.hpp"

#include <array>
#include <charconv>
#include <fstream>
#include <limits>
#include <sstream>
#include <utility>

#include <unistd.h>

namespace traceos {
namespace {

template <typename T>
std::optional<T> number(std::string_view field)
{
    T value{};
    const auto [end, error] = std::from_chars(field.data(), field.data() + field.size(), value);
    if (error != std::errc{} || end != field.data() + field.size()) {
        return std::nullopt;
    }
    return value;
}

std::optional<std::string> read_text(const std::filesystem::path& path)
{
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return std::nullopt;
    }
    // A status file grows with the task's group list, and the switch counters come last.
    std::string text;
    std::array<char, 4096> buffer{};
    while (input.read(buffer.data(), static_cast<std::streamsize>(buffer.size())) || input.gcount() > 0) {
        text.append(buffer.data(), static_cast<std::size_t>(input.gcount()));
    }
    if (input.bad()) {
        return std::nullopt;
    }
    return text;
}

std::optional<TaskStat> stat_at(const std::filesystem::path& task)
{
    const auto contents = read_text(task / "stat");
    return contents ? parse_stat(*contents) : std::nullopt;
}

void read_io(const std::filesystem::path& task, TaskSample& sample)
{
    if (const auto io = read_text(task / "io")) {
        sample.read_bytes = named_counter(*io, "read_bytes:");
        sample.write_bytes = named_counter(*io, "write_bytes:");
    }
}

void read_thread_counters(const std::filesystem::path& task, bool sched_enabled, TaskSample& sample)
{
    if (const auto status = read_text(task / "status")) {
        sample.voluntary_switches = named_counter(*status, "voluntary_ctxt_switches:");
        sample.involuntary_switches = named_counter(*status, "nonvoluntary_ctxt_switches:");
    }
    if (const auto scheduler = read_text(task / "schedstat")) {
        std::istringstream fields(*scheduler);
        std::uint64_t runtime{};
        std::uint64_t waiting{};
        if (fields >> runtime >> waiting) {
            sample.runtime_ns = runtime;
            if (sched_enabled) {
                sample.runnable_wait_ns = waiting;
            }
        }
    }
    read_io(task, sample);
}

TargetState missing_or_unreadable(const std::filesystem::path& task)
{
    std::error_code ec;
    const bool exists = std::filesystem::exists(task / "stat", ec);
    return !exists && !ec ? TargetState::missing : TargetState::unreadable;
}

} // namespace

std::optional<TaskStat> parse_stat(std::string_view line)
{
    const auto begin = line.find('(');
    const auto close = line.rfind(')');
    if (begin == line.npos || close == line.npos || close <= begin || close + 2 >= line.size()) {
        return std::nullopt;
    }
    std::istringstream stream(std::string{line.substr(close + 2)});
    std::array<std::string, 22> fields;
    for (auto& field : fields) {
        if (!(stream >> field)) {
            return std::nullopt;
        }
    }
    const auto user = number<std::uint64_t>(fields[11]);
    const auto system = number<std::uint64_t>(fields[12]);
    const auto threads = number<std::uint64_t>(fields[17]);
    const auto start = number<std::uint64_t>(fields[19]);
    const auto size = number<std::uint64_t>(fields[20]);
    const auto rss = number<std::int64_t>(fields[21]);
    if (!user || !system || !threads || !start || !size || !rss || fields[0].size() != 1 ||
        *user > std::numeric_limits<std::uint64_t>::max() - *system) {
        return std::nullopt;
    }
    return TaskStat{std::string{line.substr(begin + 1, close - begin - 1)}, fields[0][0], *start,
                    *user + *system, *size, *rss, *threads};
}

Counter named_counter(std::string_view text, std::string_view label)
{
    while (!text.empty()) {
        const auto newline = text.find('\n');
        auto line = text.substr(0, newline);
        if (line.starts_with(label)) {
            line.remove_prefix(label.size());
            const auto first = line.find_first_not_of(" \t");
            if (first == line.npos) {
                return std::nullopt;
            }
            const auto last = line.find_last_not_of(" \t\r");
            return number<std::uint64_t>(line.substr(first, last - first + 1));
        }
        if (newline == text.npos) {
            break;
        }
        text.remove_prefix(newline + 1);
    }
    return std::nullopt;
}

Procfs::Procfs(std::filesystem::path root)
    : root_(std::move(root)), ticks_per_second_(sysconf(_SC_CLK_TCK)),
      page_size_(sysconf(_SC_PAGESIZE)), scheduler_stats_enabled_(false)
{
    const auto setting = read_text(root_ / "sys/kernel/sched_schedstats");
    scheduler_stats_enabled_ = setting && (*setting == "1\n" || *setting == "1");
}

std::optional<TaskStat> Procfs::identity(int pid) const
{
    return stat_at(root_ / std::to_string(pid));
}

ProcessSample Procfs::sample(int pid, std::uint64_t start_ticks) const
{
    const auto directory = root_ / std::to_string(pid);
    ProcessSample result;
    auto stat = stat_at(directory);
    if (!stat) {
        result.state = missing_or_unreadable(directory);
        return result;
    }
    if (stat->start_ticks != start_ticks) {
        result.state = TargetState::replaced;
        return result;
    }

    result.process.stat = std::move(*stat);
    if (page_size_ > 0 && result.process.stat.rss_pages >= 0) {
        const auto pages = static_cast<std::uint64_t>(result.process.stat.rss_pages);
        const auto bytes_per_page = static_cast<std::uint64_t>(page_size_);
        if (pages <= std::numeric_limits<std::uint64_t>::max() / bytes_per_page) {
            result.process.rss_bytes = pages * bytes_per_page;
        }
    }
    read_io(directory, result.process);

    std::error_code ec;
    std::filesystem::directory_iterator entry(directory / "task", ec);
    const std::filesystem::directory_iterator end;
    for (; !ec && entry != end; entry.increment(ec)) {
        if (result.threads.size() == max_threads_per_process) {
            result.thread_scan_complete = false;
            break;
        }
        const auto tid = number<int>(entry->path().filename().string());
        if (!tid || *tid <= 0) {
            continue;
        }
        auto thread = stat_at(entry->path());
        if (!thread) {
            result.thread_scan_complete = false;
            continue;
        }
        TaskSample sample;
        sample.stat = std::move(*thread);
        read_thread_counters(entry->path(), scheduler_stats_enabled_, sample);
        const auto verified = stat_at(entry->path());
        if (!verified || verified->start_ticks != sample.stat.start_ticks) {
            result.thread_scan_complete = false;
            continue;
        }
        result.threads.emplace(*tid, std::move(sample));
    }
    result.thread_scan_complete = result.thread_scan_complete && !ec;

    const auto verified = stat_at(directory);
    if (!verified) {
        result.state = missing_or_unreadable(directory);
    } else if (verified->start_ticks != start_ticks) {
        result.state = TargetState::replaced;
    } else {
        result.state = TargetState::sampled;
    }
    return result;
}

} // namespace traceos
