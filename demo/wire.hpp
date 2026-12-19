#pragma once
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <map>
#include <stdexcept>
#include <string>
#include <system_error>
#include <utility>

namespace demo {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
using Time = Clock::time_point;
inline void check(int rc, const char* action) {
    if (rc < 0) throw std::system_error(errno,std::generic_category(),action);
}
class Fd {
    int value_;
public:
    explicit Fd(int fd) : value_(fd) { check(fd,"open descriptor"); }
    ~Fd() { if (value_>=0) ::close(value_); }
    Fd(const Fd&)=delete;
    Fd& operator=(const Fd&)=delete;
    Fd(Fd&& other) noexcept : value_(std::exchange(other.value_,-1)) {}
    int get() const { return value_; }
};
class Options {
    std::map<std::string,std::string> values_;
public:
    Options(int argc,char** argv) {
        for (int i=1;i<argc;i+=2) {
            std::string key(argv[i]);
            if (!key.starts_with("--") || i+1==argc || !values_.emplace(key,argv[i+1]).second)
                throw std::invalid_argument("expected unique --option value pairs");
        }
    }
    std::string take(const std::string& key,const std::string& fallback) {
        auto item=values_.extract(key);
        return item.empty() ? fallback : item.mapped();
    }
    int number(const std::string& key,int fallback,int lo,int hi) {
        const auto text=take(key,std::to_string(fallback));
        int v{};
        auto [end,error]=std::from_chars(text.data(),text.data()+text.size(),v);
        if (error!=std::errc{} || end!=text.data()+text.size() || v<lo || v>hi)
            throw std::invalid_argument("invalid "+key);
        return v;
    }
    void finish() const {
        if (!values_.empty()) throw std::invalid_argument("unknown option "+values_.begin()->first);
    }
};
inline sockaddr_in loopback(int port) {
    sockaddr_in a{};
    a.sin_family=AF_INET;
    a.sin_port=htons(static_cast<uint16_t>(port));
    a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    return a;
}
struct Deadline : std::runtime_error {
    Deadline() : std::runtime_error("request deadline") {}
};
inline void wait_socket(int fd,short event,Time deadline) {
    for (;;) {
        auto ms=std::chrono::ceil<std::chrono::milliseconds>(deadline-Clock::now()).count();
        if (ms<=0) throw Deadline();
        pollfd p{fd,event,0};
        int rc=::poll(&p,1,static_cast<int>(ms));
        if (rc<0 && errno==EINTR) continue;
        check(rc,"poll");
        if (!rc) throw Deadline();
        return;
    }
}
using Frame=std::array<uint32_t,2>;
enum Message : uint32_t { request=1, challenge, acknowledge, response };
inline void transfer(int fd,Frame& frame,bool writing,Time deadline) {
    auto* bytes=reinterpret_cast<char*>(frame.data());
    size_t done=0;
    while (done<sizeof(frame)) {
        if (Clock::now()>=deadline) throw Deadline();
        auto rc=writing ? ::send(fd,bytes+done,sizeof(frame)-done,MSG_NOSIGNAL)
                        : ::recv(fd,bytes+done,sizeof(frame)-done,0);
        if (rc<0 && errno==EINTR) continue;
        if (rc<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) {
            wait_socket(fd,writing ? POLLOUT : POLLIN,deadline);
            continue;
        }
        if (!rc) throw std::runtime_error("peer closed connection");
        if (rc<0) check(-1,"socket transfer");
        done+=static_cast<size_t>(rc);
    }
}
inline void send_frame(int fd,uint32_t kind,uint32_t value,Time deadline) {
    Frame f{htonl(kind),htonl(value)};
    transfer(fd,f,true,deadline);
}
inline Frame receive(int fd,Time deadline) {
    Frame f{};
    transfer(fd,f,false,deadline);
    return {ntohl(f[0]),ntohl(f[1])};
}
struct alignas(4096) Page { std::array<uint32_t,1024> words{}; };
static_assert(sizeof(Page)==4096);
inline Page page(uint32_t key) {
    Page p;
    for (uint32_t i=0;i<p.words.size();++i) p.words[i]=(key+1U)*2654435761U+i*2246822519U;
    return p;
}
inline uint32_t fold(const Page& p,uint32_t acc) {
    for (auto word:p.words) acc=(acc^word)*16777619U;
    return acc;
}
inline uint32_t expected(uint32_t key,int rounds) {
    auto p=page(key);
    uint32_t acc=2166136261U;
    for (int r=0;r<rounds;++r) acc=fold(p,acc);
    return acc;
}
}  // namespace demo
