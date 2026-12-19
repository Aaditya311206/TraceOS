#include "traceos/kernel_event.h"
#include "traceos/procfs.hpp"
#include "traceos/capture_clock.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <csignal>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <bpf/bpf.h>
#include <bpf/btf.h>
#include <bpf/libbpf.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace {

volatile std::sig_atomic_t stopping = 0;
void stop(int) { stopping = 1; }

struct Options {
    std::set<int> pids;
    std::set<int> tids;
    std::string_view family = "all";
    int duration = 5;
};

int positive(std::string_view text)
{
    int result{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), result);
    if (error != std::errc{} || end != text.data() + text.size() || result <= 0) {
        throw std::invalid_argument("expected a positive integer");
    }
    return result;
}

Options parse(int argc, char** argv)
{
    Options options;
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 == argc) {
            throw std::invalid_argument("missing option value");
        }
        const std::string_view name{argv[i]}, value{argv[i + 1]};
        if (name == "--pid") {
            options.pids.insert(positive(value));
        } else if (name == "--tid") {
            options.tids.insert(positive(value));
        } else if (name == "--duration") {
            options.duration = positive(value);
        } else if (name == "--family" && (value == "all" || value == "scheduler" || value == "syscalls" ||
                                           value == "block" || value == "tcp")) {
            options.family = value;
        } else {
            throw std::invalid_argument("unknown option or value: " + std::string(name));
        }
    }
    if (options.pids.empty() || options.pids.size() > 32 || options.tids.size() > 256 ||
        options.duration > 3600) {
        throw std::invalid_argument("select 1–32 TGIDs, at most 256 TIDs, and a duration of 1–3600 seconds");
    }
    return options;
}

struct Filter {
    traceos_config config{};
    std::vector<std::pair<traceos_key, traceos_selection>> targets;
};

unsigned long long namespace_of(const std::filesystem::path& task)
{
    struct stat info {};
    if (stat((task / "ns/pid").c_str(), &info) != 0) {
        throw std::runtime_error("could not verify the PID namespace of " + task.string());
    }
    return info.st_ino;
}

Filter select(const Options& options)
{
    const traceos::Procfs proc;
    Filter filter;
    if (proc.ticks_per_second() <= 0 || 1'000'000'000 % proc.ticks_per_second() != 0 ||
        std::filesystem::read_symlink("/proc/self").string() != std::to_string(getpid())) {
        throw std::runtime_error("unsupported procfs clock or PID namespace");
    }
    std::ifstream offsets("/proc/self/timens_offsets");
    std::string clock;
    long long seconds{}, nanos{};
    while (offsets >> clock >> seconds >> nanos) {
        if (clock == "boottime" && (seconds != 0 || nanos != 0)) {
            throw std::runtime_error("nonzero time namespace boottime offsets are unsupported");
        }
    }
    filter.config.namespace_inode = namespace_of("/proc/self");
    filter.config.nanoseconds_per_tick = 1'000'000'000ULL / proc.ticks_per_second();
    filter.config.by_thread = !options.tids.empty();
    std::set<int> matched;
    for (const int pid : options.pids) {
        const auto directory = std::filesystem::path("/proc") / std::to_string(pid);
        const auto leader = proc.identity(pid);
        const auto leader_in_task_directory = traceos::Procfs(directory / "task").identity(pid);
        std::ifstream status(directory / "status");
        std::string line;
        bool is_leader = false;
        while (std::getline(status, line)) {
            if (line.starts_with("Tgid:")) {
                is_leader = traceos::named_counter(line, "Tgid:") == static_cast<unsigned>(pid);
                break;
            }
        }
        if (!leader || !leader_in_task_directory || !is_leader ||
            leader->start_ticks != leader_in_task_directory->start_ticks ||
            namespace_of(directory) != filter.config.namespace_inode) {
            throw std::runtime_error("PID must be a readable thread-group leader in this PID namespace: " +
                                     std::to_string(pid));
        }
        const auto tgid = static_cast<unsigned>(pid);
        if (options.tids.empty()) {
            filter.targets.emplace_back(traceos_key{tgid, 0}, traceos_selection{leader->start_ticks, 0});
            continue;
        }
        const traceos::Procfs tasks(directory / "task");
        for (const int tid : options.tids) {
            if (const auto thread = tasks.identity(tid)) {
                filter.targets.emplace_back(traceos_key{tgid, static_cast<unsigned>(tid)},
                                            traceos_selection{leader->start_ticks, thread->start_ticks});
                matched.insert(tid);
            }
        }
    }
    if (matched != options.tids) {
        throw std::runtime_error("each selected TID must belong to one of the supplied TGIDs");
    }
    return filter;
}

const char* kind_name(unsigned kind)
{
    switch (kind) {
    case TRACEOS_WAKE: return "wake";
    case TRACEOS_RUNNABLE: return "runnable";
    case TRACEOS_ON_CPU: return "on_cpu";
    case TRACEOS_MIGRATE: return "migrate";
    case TRACEOS_SYSCALL: return "syscall";
    case TRACEOS_TASK_EXIT: return "task_exit";
    case TRACEOS_ORIGINAL_BIO_COMPLETE: return "original_bio_complete";
    case TRACEOS_BLOCK_ISSUE: return "block_issue";
    case TRACEOS_BLOCK_COMPLETE: return "block_complete";
    case TRACEOS_TCP_ACTIVITY: return "tcp_activity";
    default: return nullptr;
    }
}

const char* syscall_category(int number)
{
    switch (number) {
    case SYS_futex: return "futex";
    case SYS_connect: case SYS_accept: case SYS_accept4:
    case SYS_recvfrom: case SYS_recvmsg: case SYS_sendto: case SYS_sendmsg: return "socket_api";
    case SYS_pread64: case SYS_pwrite64: case SYS_fsync: case SYS_fdatasync: return "file_api";
    case SYS_read: case SYS_write: return "fd_api";
    default: return "other";
    }
}

using Object = std::unique_ptr<bpf_object, decltype(&bpf_object__close)>;
using Link = std::unique_ptr<bpf_link, decltype(&bpf_link__destroy)>;
using Ring = std::unique_ptr<ring_buffer, decltype(&ring_buffer__free)>;

struct Hook {
    const char* program;
    const char* name;
    bool required;
    bool tracing = false;
    bool extension = false;
};

constexpr Hook scheduler_hooks[] = {
    {"sched_switch", "sched_switch", true}, {"sched_wake", "sched_wakeup", false},
    {"sched_wake_new", "sched_wakeup_new", false}, {"sched_migrate", "sched_migrate_task", false},
    {"sched_exit", "sched_process_exit", false},
};
constexpr Hook syscall_hooks[] = {
    {"syscall_exit", "sys_exit", true}, {"syscall_enter", "sys_enter", true},
    {"syscall_cleanup", "sched_process_exit", false},
};

constexpr Hook block_hooks[] = {
    {"block_bio_init", "bio_init", false, true, true},
    {"block_bio_put", "bio_put", false, true, true},
    {"block_bio_uninit", "bio_uninit", false, true, true},
    {"block_original_complete", "block_bio_complete", false, false, true},
    {"block_clone", "bio_alloc_clone", false, true, true},
    {"block_crypt_buffer", "crypt_alloc_buffer", false, true, true},
    {"block_bio_end", "bio_endio", true, true},
    {"block_bio_queue", "block_bio_queue", true},
    {"block_requeue", "block_rq_requeue", false},
    {"block_complete", "block_rq_complete", true},
    {"block_issue", "block_rq_issue", true},
    {"block_submit", "submit_bio", true, true},
};
constexpr Hook tcp_hooks[] = {
    {"tcp_send", "tcp_sendmsg", true, true},
    {"tcp_receive", "tcp_recvmsg", true, true},
};

// Trampoline argument slots are ABI-dependent. Check the live BTF before enabling them.
using Btf = std::unique_ptr<btf, decltype(&btf__free)>;

bool pointer_to(const btf* types, unsigned id, std::string_view name)
{
    const auto* pointer = btf__type_by_id(types, id);
    if (!pointer || !btf_is_ptr(pointer))
        return false;
    const auto* target = btf__type_by_id(types, pointer->type);
    return target && btf_is_struct(target) && name == btf__name_by_offset(types, target->name_off);
}

bool matches_hook(const btf* types, const char* name, unsigned count, unsigned slot,
                  const char* argument, bool returns_bio = false, bool tracepoint = false)
{
    if (!types)
        return false;
    const int id = btf__find_by_name_kind(types, name, tracepoint ? BTF_KIND_TYPEDEF : BTF_KIND_FUNC);
    if (id < 0)
        return false;
    const auto* proto = btf__type_by_id(types, btf__type_by_id(types, id)->type);
    if (tracepoint && proto && btf_is_ptr(proto))
        proto = btf__type_by_id(types, proto->type);
    return proto && btf_is_func_proto(proto) && btf_vlen(proto) == count &&
           pointer_to(types, btf_params(proto)[slot].type, argument) &&
           (!returns_bio || pointer_to(types, proto->type, "bio"));
}

void configure_block_extensions(bpf_object* object, bool extensions)
{
    Btf kernel(extensions ? btf__load_vmlinux_btf() : nullptr, btf__free);
    Btf crypt(kernel ? btf__load_module_btf("dm_crypt", kernel.get()) : nullptr, btf__free);
    bool lifetime = matches_hook(kernel.get(), "bio_init", 5, 0, "bio") &&
                    matches_hook(kernel.get(), "bio_put", 1, 0, "bio") &&
                    matches_hook(kernel.get(), "bio_uninit", 1, 0, "bio");
    for (const auto& hook : block_hooks) {
        if (!hook.extension)
            continue;
        bool enabled = lifetime;
        const std::string_view program = hook.program;
        if (program == "block_clone")
            enabled &= matches_hook(kernel.get(), hook.name, 4, 1, "bio", true);
        if (program == "block_crypt_buffer")
            enabled &= matches_hook(crypt ? crypt.get() : kernel.get(), hook.name, 2, 0, "dm_crypt_io", true);
        if (program == "block_original_complete")
            enabled &= matches_hook(kernel.get(), "btf_trace_block_bio_complete", 3, 2, "bio", false, true);
        bpf_program__set_autoload(bpf_object__find_program_by_name(object, hook.program), enabled);
    }
}

struct SyscallSummary {
    unsigned long long completed{};
    unsigned long long failures{};
    unsigned long long duration_ns{};
    unsigned long long max_ns{};
};

struct Family {
    explicit Family(const char* label) : name(label) {}
    const char* name;
    Object object{nullptr, bpf_object__close};
    std::vector<Link> links;
    unsigned long long received = 0;
    unsigned long long received_block_completions = 0;
    unsigned long long received_original_bios = 0;
    bool block_lifetimes = false;
    unsigned long long out_of_range = 0;
    std::array<SyscallSummary, 1024> syscall_totals{};
    bool active = false;

    [[nodiscard]] int map(const char* label) const
    {
        auto* descriptor = bpf_object__find_map_by_name(object.get(), label);
        return descriptor ? bpf_map__fd(descriptor) : -1;
    }

    bool set_enabled(const Filter& filter, bool enabled) const
    {
        constexpr unsigned zero = 0;
        auto config = filter.config;
        config.enabled = enabled;
        config.block_lifetimes = block_lifetimes;
        return bpf_map_update_elem(map("configuration"), &zero, &config, BPF_ANY) == 0;
    }

    template <std::size_t Count>
    bool attach(const std::filesystem::path& path, const Filter& filter, const Hook (&hooks)[Count], bool extensions = true)
    {
        errno = 0;
        auto* opened = bpf_object__open_file(path.c_str(), nullptr);
        if (!opened || libbpf_get_error(opened)) {
            std::cerr << name << ": could not open " << path << '\n';
            return false;
        }
        object.reset(opened);
        const bool is_block = std::string_view(name) == "block";
        if (is_block)
            configure_block_extensions(object.get(), extensions);
        const int load_status = bpf_object__load(object.get());
        if (load_status != 0) {
            std::cerr << name << ": kernel rejected the BPF object (" << load_status << ")\n";
            if (is_block && extensions)
                return attach(path, filter, hooks, false);
            return false;
        }
        if (!set_enabled(filter, false)) {
            std::cerr << name << ": could not configure the PID namespace\n";
            return false;
        }
        for (const auto& [key, selection] : filter.targets) {
            if (bpf_map_update_elem(map("selected"), &key, &selection, BPF_ANY) != 0) {
                std::cerr << name << ": could not configure target map\n";
                return false;
            }
        }

        bool required_ok = true;
        unsigned lifetime_hooks = 0;
        links.reserve(Count);
        for (const auto& hook : hooks) {
            auto* program = bpf_object__find_program_by_name(object.get(), hook.program);
            errno = 0;
            auto* link = program && bpf_program__autoload(program) ? (hook.tracing ? bpf_program__attach_trace(program) :
                                                 bpf_program__attach_raw_tracepoint(program, hook.name))
                                 : nullptr;
            const int attach_error = link ? static_cast<int>(libbpf_get_error(link)) : -errno;
            const bool available = link && !attach_error;
            bpf_prog_info info{};
            if (available) {
                links.emplace_back(link, bpf_link__destroy);
                const std::string_view prog = hook.program;
                if (prog == "block_bio_init" || prog == "block_bio_uninit" || prog == "block_bio_put")
                    ++lifetime_hooks;
                __u32 size = sizeof(info);
                if (bpf_obj_get_info_by_fd(bpf_program__fd(program), &info, &size) != 0) {
                    info.id = 0;
                }
            } else if (hook.required) {
                required_ok = false;
            }
            std::cout << "{\"type\":\"kernel_probe\",\"family\":\"" << name << "\",\"hook\":\""
                      << hook.name << "\",\"attached\":" << (available ? "true" : "false")
                      << ",\"program_id\":" << info.id << ",\"attach_error\":"
                      << (available ? 0 : attach_error ? attach_error : -ENOENT) << "}\n";
        }
        block_lifetimes = lifetime_hooks == 3;
        if (!required_ok) {
            links.clear();
            return false;
        }
        return true;
    }

    bool summary() const
    {
        const char* labels[] = {"emitted", "ring_drops", "state_failures", "syscall_entries", "unpaired_exits"};
        static_assert(std::size(labels) == TRACEOS_COUNT);
        const int cpus = libbpf_num_possible_cpus();
        std::vector<unsigned long long> values(static_cast<std::size_t>(std::max(0, cpus)));
        bool readable = true;
        std::cout << "{\"type\":\"kernel_loss\",\"family\":\"" << name
                  << "\",\"received\":" << received;
        for (unsigned key = 0; key < TRACEOS_COUNT; ++key) {
            std::cout << ",\"" << labels[key] << "\":";
            if (values.empty() || bpf_map_lookup_elem(map("counters"), &key, values.data()) != 0) {
                std::cout << "null";
                readable = false;
                continue;
            }
            unsigned long long sum = 0;
            for (const auto value : values) {
                sum += value;
            }
            std::cout << sum;
        }
        if (std::string_view(name) == "syscalls") {
            unsigned zero = 0;
            std::cout << ",\"last_unpaired_exit_ns\":";
            if (values.empty() || bpf_map_lookup_elem(map("unmatched_time"), &zero, values.data()) != 0) {
                std::cout << "null";
            } else {
                std::cout << *std::max_element(values.begin(), values.end());
            }
        }
        std::cout << ",\"syscall_number_out_of_range\":" << out_of_range << "}\n";
        for (std::size_t number = 0; number < syscall_totals.size(); ++number) {
            const auto& item = syscall_totals[number];
            if (item.completed) {
                std::cout << "{\"type\":\"kernel_syscall_summary\",\"syscall\":" << number
                          << ",\"observed_completions\":" << item.completed
                          << ",\"observed_failures\":" << item.failures
                          << ",\"observed_duration_ns\":" << item.duration_ns
                          << ",\"observed_max_ns\":" << item.max_ns << "}\n";
            }
        }
        if (std::string_view(name) == "block") {
            constexpr const char* block_labels[] = {"submit_selected", "submit_saved", "queue_matched", "queue_selected_without_origin", "issue_selected_without_origin", "issue_merged_selected", "issue_other_op", "issue_paired", "requeue_paired", "complete_partial", "complete_identity_mismatch", "complete_paired", "bio_end_matched", "clone_linked", "crypt_buffer_linked", "descendant_complete_paired"};
            static_assert(std::size(block_labels) == TRACEOS_BLOCK_DIAG_COUNT);
            std::cout << "{\"type\":\"kernel_block_diagnostics\",\"observed_completions\":"
                      << received_block_completions << ",\"latency_available\":"
                      << (received_block_completions ? "true" : "false")
                      << ",\"observed_original_bio_completions\":" << received_original_bios;
            for (unsigned key = 0; key < TRACEOS_BLOCK_DIAG_COUNT; ++key) {
                std::cout << ",\"" << block_labels[key] << "\":";
                if (values.empty() || bpf_map_lookup_elem(map("block_diagnostics"), &key, values.data()) != 0) {
                    std::cout << "null";
                    readable = false;
                } else {
                    unsigned long long total = 0;
                    for (auto count : values)
                        total += count;
                    std::cout << total;
                }
            }
            std::cout << "}\n";
        }
        return readable;
    }
};

int receive(void* context, void* payload, std::size_t size)
{
    if (size != sizeof(traceos_event)) {
        return -EPROTO;
    }
    traceos_event event{};
    std::memcpy(&event, payload, sizeof(event));
    const auto* kind = kind_name(event.kind);
    if (!kind) {
        return -EPROTO;
    }
    auto& family = *static_cast<Family*>(context);
    ++family.received;
    if (event.kind == TRACEOS_ORIGINAL_BIO_COMPLETE)
        ++family.received_original_bios;
    if (event.kind == TRACEOS_BLOCK_COMPLETE) {
        ++family.received_block_completions;
    }
    std::cout << "{\"type\":\"kernel_event\",\"source\":\"ebpf\",\"family\":\"" << family.name
              << "\",\"event\":\"" << kind << "\",\"ts_ns\":" << event.ts_ns
              << ",\"duration_ns\":" << event.duration_ns << ",\"tgid\":" << event.tgid
              << ",\"tid\":" << event.tid << ",\"task_start_ns\":" << event.task_start_ns
              << ",\"cpu\":" << event.cpu << ",\"detail\":" << event.detail;
    if (event.kind == TRACEOS_SYSCALL) {
        if (event.detail >= 0 && static_cast<std::size_t>(event.detail) < family.syscall_totals.size()) {
            auto& item = family.syscall_totals[static_cast<std::size_t>(event.detail)];
            ++item.completed;
            item.failures += event.error_number != 0;
            item.duration_ns += event.duration_ns;
            item.max_ns = std::max(item.max_ns, event.duration_ns);
        } else {
            ++family.out_of_range;
        }
        std::cout << ",\"syscall\":" << event.detail << ",\"errno\":" << event.error_number
                  << ",\"category\":\"" << syscall_category(event.detail) << '"';
    }
    if (event.kind == TRACEOS_BLOCK_ISSUE || event.kind == TRACEOS_BLOCK_COMPLETE ||
        event.kind == TRACEOS_ORIGINAL_BIO_COMPLETE) {
        std::cout << ",\"operation\":\"" << (event.detail == 0 ? "read" : "write")
                  << "\",\"attribution\":\""
                  << (event.kind == TRACEOS_ORIGINAL_BIO_COMPLETE ? "original_bio_submitter" : "single_bio_submitter") << '"'
                  << ",\"block_status\":" << event.error_number;
    } else if (event.kind == TRACEOS_TCP_ACTIVITY) {
        std::cout << ",\"direction\":\"" << (event.detail == 1 ? "send" : "receive")
                  << "\",\"srtt_ns\":";
        if (event.duration_ns) {
            std::cout << event.duration_ns;
        } else {
            std::cout << "null";
        }
        std::cout << ",\"socket_retransmits_total\":" << static_cast<unsigned>(event.error_number);
    }
    std::cout << "}\n";
    return std::cout ? 0 : -EIO;
}

int collect(const Options& options)
{
    const auto filter = select(options);
    const auto directory = std::filesystem::read_symlink("/proc/self/exe").parent_path();
    Family scheduler("scheduler"), syscalls("syscalls"), block("block"), tcp("tcp");
    const std::array<Family*, 4> families{&scheduler, &syscalls, &block, &tcp};
    Ring ring(nullptr, ring_buffer__free);
    const auto add_ring = [&](Family& family) {
        if (!ring) {
            ring.reset(ring_buffer__new(family.map("events"), receive, &family, nullptr));
            return static_cast<bool>(ring);
        }
        return ring_buffer__add(ring.get(), family.map("events"), receive, &family) == 0;
    };

    struct sigaction handler {};
    handler.sa_handler = stop;
    sigemptyset(&handler.sa_mask);
    if (sigaction(SIGTERM, &handler, nullptr) != 0 || sigaction(SIGINT, &handler, nullptr) != 0) {
        throw std::runtime_error("could not install signal handlers");
    }
    std::cout << "{\"type\":\"kernel_meta\",\"schema\":1,\"clock\":\"CLOCK_MONOTONIC\",\"filter\":\""
              << (options.tids.empty() ? "tgid" : "tid") << "\""
              << ",\"started_ns\":" << traceos::capture_monotonic_ns()
              << ",\"ticks_per_second\":" << sysconf(_SC_CLK_TCK);
    traceos::append_clock_domain(std::cout);
    std::cout << "}\n";
    for (const auto& [key, selection] : filter.targets) {
        std::cout << "{\"type\":\"kernel_target\",\"tgid\":" << key.tgid << ",\"tid\":" << key.tid
                  << ",\"process_start_ticks\":" << selection.leader_ticks
                  << ",\"task_start_ticks\":" << selection.task_ticks << "}\n";
    }
    auto ready = [&](Family& family, bool attached) {
        family.active = attached && add_ring(family) && family.set_enabled(filter, true);
        if (!family.active) {
            family.links.clear();
        }
        std::cout << "{\"type\":\"kernel_family\",\"family\":\"" << family.name
                  << "\",\"active\":" << (family.active ? "true" : "false") << "}\n";
    };
    if (options.family == "all" || options.family == "scheduler") {
        ready(scheduler, scheduler.attach(directory / "traceos-scheduler.bpf.o", filter, scheduler_hooks));
    }
    if (options.family == "all" || options.family == "syscalls") {
        ready(syscalls, syscalls.attach(directory / "traceos-syscalls.bpf.o", filter, syscall_hooks));
    }
    if (options.family == "all" || options.family == "block") {
        ready(block, block.attach(directory / "traceos-block.bpf.o", filter, block_hooks));
    }
    if (options.family == "all" || options.family == "tcp") {
        ready(tcp, tcp.attach(directory / "traceos-tcp.bpf.o", filter, tcp_hooks));
    }
    const bool active = std::any_of(families.begin(), families.end(), [](const Family* family) {
        return family->active;
    });
    std::cout << "{\"type\":\"kernel_ready\",\"active\":"
              << (active ? "true" : "false")
              << ",\"collector_pid\":" << getpid() << "}\n" << std::flush;
    if (!active) {
        std::cerr << "No selected kernel family available. Use traceos profile for procfs capture.\n";
        return 2;
    }

    using Clock = std::chrono::steady_clock;
    const auto deadline = Clock::now() + std::chrono::seconds(options.duration);
    int error = 0;
    while (!stopping && Clock::now() < deadline) {
        const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - Clock::now());
        const int polled = ring_buffer__poll(ring.get(), static_cast<int>(std::clamp(remaining.count(),
                                                     decltype(remaining.count()){1},
                                                     decltype(remaining.count()){100})));
        if (polled > 0) {
            std::cout.flush();
            if (!std::cout) {
                error = -EIO;
                break;
            }
        }
        if (polled < 0 && polled != -EINTR) {
            error = polled;
            break;
        }
    }
    for (Family* family : families) {
        if (family->active) {
            family->set_enabled(filter, false);
            family->links.clear();
        }
    }
    if (!error) {
        int consumed = 0;
        while ((consumed = ring_buffer__consume(ring.get())) > 0) {}
        if (consumed < 0) {
            error = consumed;
        }
    }
    for (Family* family : families) {
        if (family->active && !family->summary() && !error) {
            error = -EIO;
        }
    }
    std::cout << "{\"type\":\"kernel_end\",\"reason\":\""
              << (error ? "error" : stopping ? "signal" : "duration") << "\",\"error\":" << error
              << ",\"ts_ns\":" << traceos::capture_monotonic_ns() << "}\n" << std::flush;
    return error || !std::cout ? 1 : 0;
}

} // namespace

int main(int argc, char** argv)
{
    if (argc == 2 && std::string_view(argv[1]) == "--help") {
        std::cout << "traceos kernel --pid TGID [--pid TGID ...] [--tid TID ...]"
                     " [--family all|scheduler|syscalls|block|tcp] [--duration SECONDS]\n";
        return 0;
    }
    try {
        return collect(parse(argc, argv));
    } catch (const std::exception& error) {
        std::cerr << "traceos kernel: " << error.what() << '\n';
        return 1;
    }
}
