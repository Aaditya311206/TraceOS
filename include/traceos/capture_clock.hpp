#pragma once

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <ostream>
#include <stdexcept>
#include <string>
#include <string_view>

#include <sys/stat.h>
#include <time.h>

namespace traceos {

inline std::uint64_t capture_monotonic_ns()
{
    timespec time{};
    if (clock_gettime(CLOCK_MONOTONIC, &time) != 0) {
        throw std::runtime_error("could not read CLOCK_MONOTONIC");
    }
    return static_cast<std::uint64_t>(time.tv_sec) * 1'000'000'000ULL +
           static_cast<std::uint64_t>(time.tv_nsec);
}

inline void append_clock_domain(std::ostream& output)
{
    std::ifstream boot("/proc/sys/kernel/random/boot_id");
    std::string boot_id;
    boot >> boot_id;
    constexpr std::string_view boot_chars{"0123456789abcdef-"};
    const bool valid = boot_id.size() == 36 && std::all_of(boot_id.begin(), boot_id.end(),
        [&](char ch) { return boot_chars.find(ch) != std::string_view::npos; });
    output << ",\"boot_id\":";
    if (valid) {
        output << '"' << boot_id << '"';
    } else {
        output << "null";
    }
    output << ",\"pid_namespace_inode\":";
    struct stat pid_namespace {};
    if (stat("/proc/self/ns/pid", &pid_namespace) == 0) {
        output << pid_namespace.st_ino;
    } else {
        output << "null";
    }

    std::ifstream offsets("/proc/self/timens_offsets");
    std::string clock;
    long long seconds{}, nanos{};
    bool monotonic = false, boottime = false;
    while (offsets >> clock >> seconds >> nanos) {
        if (clock == "monotonic") {
            monotonic = seconds == 0 && nanos == 0;
        } else if (clock == "boottime") {
            boottime = seconds == 0 && nanos == 0;
        }
    }
    output << ",\"embedded_monotonic_offset_zero\":" << (monotonic && boottime ? "true" : "false");
}

}
