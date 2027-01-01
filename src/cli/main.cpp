#include "traceos/procfs.hpp"
#include "traceos/capture_clock.hpp"

#include <algorithm>
#include <charconv>
#include <csignal>
#include <filesystem>
#include <iostream>
#include <limits>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

#include <cerrno>
#include <time.h>
#include <sys/utsname.h>
#include <unistd.h>

namespace {

constexpr std::uint64_t ns_per_second = 1'000'000'000;
constexpr std::uint64_t ns_per_ms = 1'000'000;
constexpr std::size_t max_targets = 32;
volatile std::sig_atomic_t stopping = 0;

void request_stop(int) { stopping = 1; }

struct Options {
    std::set<int> pids;
    int duration{30};
    int interval{1000};
    std::string workload;
};

struct Target {
    std::uint64_t start_ticks;
    std::map<int, std::uint64_t> threads;
};

void usage(std::ostream& out)
{
    out << "Usage:\n"
        << "  traceos doctor\n"
        << "  traceos kernel --help\n"
        << "  traceos profile --pid PID [--pid PID ...] [--duration SECONDS]"
           " [--interval-ms MS] [--workload LABEL]\n"
        << "  traceos report CAPTURE.ndjson [--json]\n"
        << "  traceos compare BASELINE.ndjson CURRENT.ndjson [--json]\n"
        << "  traceos compare --series BASELINE.json CURRENT.json [--json]\n"
        << "  traceos aggregate [--procfs CAPTURE] [--kernel CAPTURE] [--window-ms MS]\n"
        << "  traceos diagnose-phase --kernel FILE --aggregate FILE --application FILE --protocol FILE [--reference FILE]\n"
        << "  traceos diagnose CAPTURE_OR_AGGREGATE [--json] [--window-ms MS] [--thresholds FILE] [--evidence FILE]\n"
        << "  traceos detect AGGREGATE [--json] [--thresholds FILE] [--evidence FILE]\n"
        << "  traceos cpu-context PID\n";
}

int integer(std::string_view text, int minimum, int maximum)
{
    int value{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size() || value < minimum || value > maximum) {
        throw std::invalid_argument("out-of-range integer: " + std::string(text));
    }
    return value;
}

Options options(int argc, char* argv[])
{
    Options result;
    for (int index = 2; index < argc; ++index) {
        const std::string_view key{argv[index]};
        if (index + 1 == argc) {
            throw std::invalid_argument("missing value for " + std::string(key));
        }
        const std::string_view value{argv[++index]};
        if (key == "--pid") {
            result.pids.insert(integer(value, 1, std::numeric_limits<int>::max()));
        } else if (key == "--duration") {
            result.duration = integer(value, 1, 86'400);
        } else if (key == "--interval-ms") {
            result.interval = integer(value, 50, 60'000);
        } else if (key == "--workload") {
            if (value.empty() || value.size() > 120) {
                throw std::invalid_argument("workload label must contain 1 to 120 bytes");
            }
            result.workload = value;
        } else {
            throw std::invalid_argument("unknown option: " + std::string(key));
        }
    }
    if (result.pids.empty() || result.pids.size() > max_targets) {
        throw std::invalid_argument("provide 1 to 32 distinct --pid values");
    }
    return result;
}

std::uint64_t monotonic_ns()
{
    timespec time{};
    if (clock_gettime(CLOCK_MONOTONIC, &time) != 0) {
        throw std::system_error(errno, std::generic_category(), "clock_gettime");
    }
    return static_cast<std::uint64_t>(time.tv_sec) * ns_per_second +
           static_cast<std::uint64_t>(time.tv_nsec);
}

void sleep_until(std::uint64_t target)
{
    const timespec time{static_cast<time_t>(target / ns_per_second),
                        static_cast<long>(target % ns_per_second)};
    while (!stopping) {
        const int error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &time, nullptr);
        if (error == 0) {
            return;
        }
        if (error != EINTR) {
            throw std::system_error(error, std::generic_category(), "clock_nanosleep");
        }
    }
}

// Length of the valid UTF-8 character that starts the text, or 0.
std::size_t utf8_length(std::string_view text)
{
    const auto byte = [&](std::size_t index) { return static_cast<unsigned char>(text[index]); };
    const unsigned lead = byte(0);
    const std::size_t length = lead < 0x80 ? 1 : lead < 0xc2 ? 0 : lead < 0xe0 ? 2 : lead < 0xf0 ? 3 : lead < 0xf5 ? 4 : 0;
    if (length > text.size()) {
        return 0;
    }
    for (std::size_t index = 1; index < length; ++index) {
        if ((byte(index) & 0xc0) != 0x80) {
            return 0;
        }
    }
    // Overlong forms, surrogates and values above U+10FFFF are not characters.
    if (length > 2 && ((lead == 0xe0 && byte(1) < 0xa0) || (lead == 0xed && byte(1) >= 0xa0) ||
                       (lead == 0xf0 && byte(1) < 0x90) || (lead == 0xf4 && byte(1) >= 0x90))) {
        return 0;
    }
    return length;
}

void quote(std::string_view text)
{
    constexpr std::string_view hex{"0123456789abcdef"};
    std::cout << '"';
    while (!text.empty()) {
        const auto value = static_cast<unsigned char>(text.front());
        const std::size_t length = utf8_length(text);
        if (value == '"' || value == '\\') {
            std::cout << '\\' << text.front();
        } else if (value < 0x20 || value == 0x7f) {
            std::cout << "\\u00" << hex[value >> 4] << hex[value & 15];
        } else if (length == 0) {
            std::cout << "\\ufffd"; // The kernel can cut a name inside a character.
        } else {
            std::cout << text.substr(0, length);
        }
        text.remove_prefix(std::max<std::size_t>(length, 1));
    }
    std::cout << '"';
}

std::string kernel_version()
{
    utsname info{};
    return uname(&info) == 0 ? std::string{info.release} : "unknown";
}

void field(std::string_view name, traceos::Counter value)
{
    std::cout << ",\"" << name << "\":";
    if (value) {
        std::cout << *value;
    } else {
        std::cout << "null";
    }
}

void lifecycle(std::uint64_t time, int pid, int tid, std::uint64_t process_start,
               std::uint64_t task_start, std::string_view event, std::string_view reason)
{
    std::cout << "{\"type\":\"lifecycle\",\"ts_ns\":" << time << ",\"pid\":" << pid
              << ",\"tid\":" << tid << ",\"process_start_ticks\":" << process_start
              << ",\"task_start_ticks\":" << task_start << ",\"event\":";
    quote(event);
    std::cout << ",\"reason\":";
    quote(reason);
    std::cout << "}\n";
}

void sample(std::uint64_t time, std::uint64_t index, int pid, int tid, std::uint64_t process_start,
            const traceos::TaskSample& task, bool complete_scan)
{
    std::cout << "{\"type\":\"sample\",\"source\":\"procfs\",\"scope\":\""
              << (tid == 0 ? "process" : "thread") << "\",\"ts_ns\":" << time
              << ",\"sample_index\":" << index << ",\"pid\":" << pid << ",\"tid\":" << tid
              << ",\"process_start_ticks\":" << process_start
              << ",\"task_start_ticks\":" << task.stat.start_ticks << ",\"comm\":";
    quote(task.stat.name);
    std::cout << ",\"state\":";
    quote(std::string_view(&task.stat.state, 1));
    if (tid == 0) {
        std::cout << ",\"thread_scan_complete\":" << (complete_scan ? "true" : "false")
                  << ",\"thread_count\":" << task.stat.thread_count;
    }
    field("cpu_ticks", task.stat.cpu_ticks);
    field("rss_bytes", task.rss_bytes);
    field("virtual_bytes", tid == 0 ? traceos::Counter{task.stat.virtual_bytes} : std::nullopt);
    field("voluntary_switches", task.voluntary_switches);
    field("involuntary_switches", task.involuntary_switches);
    field("runtime_ns", task.runtime_ns);
    field("runnable_wait_ns", task.runnable_wait_ns);
    field("read_bytes", task.read_bytes);
    field("write_bytes", task.write_bytes);
    std::cout << "}\n";
}

bool collect(const traceos::Procfs& proc, int pid, Target& target, std::uint64_t time, std::uint64_t index)
{
    const auto reading = proc.sample(pid, target.start_ticks);
    using traceos::TargetState;
    if (reading.state == TargetState::unreadable) {
        lifecycle(time, pid, 0, target.start_ticks, target.start_ticks, "sample_gap", "procfs_unreadable");
        return true;
    }
    if (reading.state == TargetState::missing || reading.state == TargetState::replaced) {
        const auto reason = reading.state == TargetState::missing ? "procfs_disappeared" : "pid_reused";
        lifecycle(time, pid, 0, target.start_ticks, target.start_ticks, "process_exit_observed", reason);
        return false;
    }

    sample(time, index, pid, 0, target.start_ticks, reading.process, reading.thread_scan_complete);
    for (const auto& [tid, thread] : reading.threads) {
        const auto previous = target.threads.find(tid);
        if (previous == target.threads.end() || previous->second != thread.stat.start_ticks) {
            if (previous != target.threads.end()) {
                lifecycle(time, pid, tid, target.start_ticks, previous->second, "thread_exit_observed", "tid_reused");
            }
            if (target.threads.size() < traceos::max_threads_per_process || previous != target.threads.end()) {
                target.threads.insert_or_assign(tid, thread.stat.start_ticks);
                lifecycle(time, pid, tid, target.start_ticks, thread.stat.start_ticks, "thread_seen", "procfs_scan");
            }
        }
        sample(time, index, pid, tid, target.start_ticks, thread, reading.thread_scan_complete);
    }
    if (reading.thread_scan_complete) {
        for (auto it = target.threads.begin(); it != target.threads.end();) {
            if (reading.threads.contains(it->first)) {
                ++it;
            } else {
                lifecycle(time, pid, it->first, target.start_ticks, it->second, "thread_exit_observed", "procfs_disappeared");
                it = target.threads.erase(it);
            }
        }
    }
    if (reading.process.stat.thread_count <= 1 &&
        (reading.process.stat.state == 'Z' || reading.process.stat.state == 'X')) {
        lifecycle(time, pid, 0, target.start_ticks, target.start_ticks, "process_exit_observed", "terminal_task_state");
        return false;
    }
    return true;
}

int profile(const Options& args)
{
    const traceos::Procfs proc;
    if (proc.ticks_per_second() <= 0 || proc.page_size() <= 0) {
        throw std::runtime_error("Linux clock tick or page size unavailable");
    }
    struct sigaction handler {};
    handler.sa_handler = request_stop;
    sigemptyset(&handler.sa_mask);
    if (sigaction(SIGINT, &handler, nullptr) != 0 || sigaction(SIGTERM, &handler, nullptr) != 0) {
        throw std::system_error(errno, std::generic_category(), "sigaction");
    }

    std::map<int, Target> targets;
    for (const int pid : args.pids) {
        if (const auto identity = proc.identity(pid)) {
            targets.emplace(pid, Target{identity->start_ticks, {}});
        } else {
            std::cerr << "traceos: PID " << pid << " is missing or unreadable\n";
        }
    }
    if (targets.empty()) {
        return 1;
    }

    const auto start = monotonic_ns();
    const auto deadline = start + static_cast<std::uint64_t>(args.duration) * ns_per_second;
    const auto interval = static_cast<std::uint64_t>(args.interval) * ns_per_ms;
    std::cout << "{\"type\":\"meta\",\"schema\":1,\"collector\":\"procfs\",\"clock\":\"CLOCK_MONOTONIC\""
              << ",\"started_ns\":" << start << ",\"ticks_per_second\":" << proc.ticks_per_second()
              << ",\"interval_ms\":" << args.interval << ",\"requested_duration_seconds\":" << args.duration
              << ",\"online_cpus\":" << sysconf(_SC_NPROCESSORS_ONLN)
              << ",\"runnable_wait_enabled\":" << (proc.scheduler_stats_enabled() ? "true" : "false")
              << ",\"kernel\":";
    quote(kernel_version());
    std::cout << ",\"workload\":";
    if (args.workload.empty()) {
        std::cout << "null";
    } else {
        quote(args.workload);
    }
    traceos::append_clock_domain(std::cout);
    std::cout << "}\n";
    for (const int pid : args.pids) {
        const auto entry = targets.find(pid);
        const auto available = entry != targets.end();
        const auto ticks = available ? entry->second.start_ticks : 0;
        lifecycle(start, pid, 0, ticks, ticks, available ? "process_seen" : "target_unavailable",
                  available ? "explicit_selection" : "missing_or_unreadable");
    }
    std::uint64_t index = 0;
    while (!stopping) {
        const auto now = monotonic_ns();
        for (auto entry = targets.begin(); entry != targets.end();) {
            if (collect(proc, entry->first, entry->second, now, index)) {
                ++entry;
            } else {
                entry = targets.erase(entry);
            }
        }
        ++index;
        std::cout.flush();
        if (!std::cout) {
            throw std::runtime_error("capture output failed");
        }
        if (now >= deadline || targets.empty() || stopping) {
            break;
        }
        const auto after_scan = monotonic_ns();
        const auto next = start + ((after_scan - start) / interval + 1) * interval;
        sleep_until(std::min(next, deadline));
    }
    const auto end = monotonic_ns();
    std::cout << "{\"type\":\"end\",\"ts_ns\":" << end << ",\"sample_rounds\":" << index
              << ",\"reason\":\"" << (stopping ? "signal" : targets.empty() ? "targets_exited" : "duration")
              << "\"}\n";
    std::cout.flush();
    return std::cout ? 0 : 1;
}

int doctor()
{
    const traceos::Procfs proc;
    const bool proc_ok = proc.identity(static_cast<int>(getpid())).has_value();
    const auto readable = [](const char* path) { return access(path, R_OK) == 0; };
    std::error_code executable_error;
    const auto executable = std::filesystem::read_symlink("/proc/self/exe", executable_error);
    const bool kernel_cli = !executable_error && access((executable.parent_path() / "traceos-kernel").c_str(), X_OK) == 0;
    std::cout << "Kernel: " << kernel_version() << "\n"
              << "procfs: " << (proc_ok ? "readable" : "unavailable") << "\n"
              << "procfs scheduler wait: " << (proc.scheduler_stats_enabled() ? "enabled" : "unavailable") << "\n"
              << "Kernel BTF: " << (readable("/sys/kernel/btf/vmlinux") ? "readable" : "unavailable to caller") << "\n"
              << "Tracefs: " << (readable("/sys/kernel/tracing/available_events") ||
                                     readable("/sys/kernel/debug/tracing/available_events")
                                     ? "readable" : "unavailable to caller") << "\n"
              << "Collector: procfs (default)\n"
              << "Optional eBPF CLI: " << (kernel_cli ? "available; use traceos kernel --help" : "not built") << "\n";
    return proc_ok && proc.ticks_per_second() > 0 && proc.page_size() > 0 ? 0 : 1;
}

int kernel_command(char* argv[])
{
    const auto program = std::filesystem::read_symlink("/proc/self/exe").parent_path() / "traceos-kernel";
    execv(program.c_str(), argv + 1);
    const int error = errno;
    if (error == ENOENT) {
        throw std::runtime_error("kernel collector unavailable; build with TRACEOS_EBPF=ON or use traceos profile");
    }
    throw std::system_error(error, std::generic_category(), "launch kernel collector");
}

int analysis_command(int argc, char* argv[])
{
    const std::string_view command{argv[1]};
    const bool report_command = command == "report" || command == "compare";
    const char* name = "report.py";
    if (command == "aggregate") {
        name = "aggregate.py";
    } else if (command == "diagnose-phase") {
        name = "phase.py";
    } else if (command == "diagnose") {
        name = "diagnose.py";
    } else if (command == "detect") {
        name = "detect.py";
    } else if (command == "cpu-context") {
        name = "cpu_context.py";
    }
    const auto script = std::filesystem::read_symlink("/proc/self/exe").parent_path() / name;
    std::vector<std::string> arguments{"python3", script.string()};
    for (int index = report_command ? 1 : 2; index < argc; ++index) {
        arguments.emplace_back(argv[index]);
    }
    std::vector<char*> exec_args;
    for (auto& argument : arguments) {
        exec_args.push_back(argument.data());
    }
    exec_args.push_back(nullptr);
    execvp(exec_args[0], exec_args.data());
    throw std::system_error(errno, std::generic_category(), "launch Python report");
}

} // namespace

int main(int argc, char* argv[])
{
    try {
        if (argc == 2 && std::string_view{argv[1]} == "--help") {
            usage(std::cout);
            return 0;
        }
        if (argc >= 2) {
            const std::string_view command{argv[1]};
            if (command == "doctor" && argc == 2) {
                return doctor();
            }
            if (command == "profile") {
                return profile(options(argc, argv));
            }
            if (command == "kernel") {
                return kernel_command(argv);
            }
            if (command == "report" || command == "compare" || command == "aggregate" ||
                command == "detect" || command == "diagnose" || command == "diagnose-phase" || command == "cpu-context") {
                return analysis_command(argc, argv);
            }
        }
        usage(std::cerr);
        return 2;
    } catch (const std::invalid_argument& error) {
        std::cerr << "traceos: " << error.what() << '\n';
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "traceos: " << error.what() << '\n';
        return 1;
    }
}
