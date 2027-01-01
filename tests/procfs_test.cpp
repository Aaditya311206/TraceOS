#include "traceos/procfs.hpp"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>

#include <unistd.h>

namespace {

bool check(bool passed, std::string_view description)
{
    if (!passed) {
        std::cerr << description << '\n';
    }
    return passed;
}

// A task in many groups has a status file well above 4 KiB, with the switch counters at its end.
bool reads_switches_after_long_group_list()
{
    const auto root = std::filesystem::temp_directory_path() / ("traceos-procfs-test-" + std::to_string(getpid()));
    const auto process = root / "7", task = process / "task" / "7";
    std::filesystem::create_directories(task);
    const std::string stat = "7 (many groups) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 1 18 19 20 21\n";
    std::ofstream(process / "stat") << stat;
    std::ofstream(task / "stat") << stat;
    std::ofstream status(task / "status");
    status << "Name:\tmany groups\nGroups:\t";
    for (int group = 100000; group < 101000; ++group) {
        status << group << ' ';
    }
    status << "\nvoluntary_ctxt_switches:\t41\nnonvoluntary_ctxt_switches:\t5\n";
    status.close();
    const auto sample = traceos::Procfs(root).sample(7, 19);
    std::filesystem::remove_all(root);
    const auto thread = sample.threads.find(7);
    return thread != sample.threads.end() && thread->second.voluntary_switches == 41 &&
           thread->second.involuntary_switches == 5;
}

}

int main()
{
    const auto good = traceos::parse_stat(
        "314 (worker ) name\nX) R 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21\n");
    bool passed = check(good && good->name == "worker ) name\nX" && good->state == 'R' &&
                        good->cpu_ticks == 23 && good->thread_count == 17 && good->start_ticks == 19 &&
                        good->virtual_bytes == 20 && good->rss_pages == 21, "valid proc stat parsed incorrectly");
    passed &= check(!traceos::parse_stat("314 (short) R 1 2"), "truncated stat accepted");
    passed &= check(!traceos::parse_stat(
        "1 (x) R 1 2 3 4 5 6 7 8 9 10 18446744073709551615 1 13 14 15 16 17 18 19 20 21"),
        "overflowing CPU ticks accepted");
    const auto value = traceos::named_counter("rchar: 20\nread_bytes:\t42\nwrite_bytes: 0\n", "read_bytes:");
    passed &= check(value && *value == 42, "I/O counter not parsed");
    passed &= check(!traceos::named_counter("nonvoluntary_ctxt_switches: 3\n", "voluntary_ctxt_switches:"),
                    "similar counter labels collided");
    passed &= check(!traceos::named_counter("read_bytes: -2\n", "read_bytes:"),
                    "negative unsigned counter accepted");
    passed &= check(reads_switches_after_long_group_list(), "context switches lost after a long group list");
    return passed ? 0 : 1;
}
