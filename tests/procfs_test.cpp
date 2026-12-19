#include "traceos/procfs.hpp"

#include <iostream>
#include <string_view>

namespace {

bool check(bool passed, std::string_view description)
{
    if (!passed) {
        std::cerr << description << '\n';
    }
    return passed;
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
    return passed ? 0 : 1;
}
