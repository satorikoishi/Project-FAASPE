#include "zmq_server.h"
#ifdef FAASPE_T1
#include "store/revision_replay.hpp"
#endif
#include <zmq.hpp>
#include <chrono>
#include <thread>
#include "jkv.pb.h"
#include "util/config.hpp"
#ifdef FAASPE_OFFLOAD
#include "offload.hpp"
#endif
#ifdef FAASPE_T4
#include <condition_variable>
#include <deque>
namespace {
using Tick = std::chrono::steady_clock;
thread_local Tick::time_point received, dispatched;
thread_local size_t ahead;
int64_t ns(Tick::time_point t) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(t.time_since_epoch()).count();
}
}
#endif

namespace {
constexpr const char* HEARTBEAT_PREFIX = "HEARTBEAT:";

bool is_heartbeat_key(const std::string& key) {
    return key.rfind(HEARTBEAT_PREFIX, 0) == 0;
}

int64_t parse_extra_load_us(const Request& request) {
    if (!request.has_payload() || request.payload().value().empty()) {
        return 0;
    }
    try {
        return std::stoll(request.payload().value());
    } catch (...) {
        spdlog::warn("Invalid heartbeat extra load: {}", request.payload().value());
        return 0;
    }
}
}

ZMQServer::ZMQServer(AbstractKVStore& store, const std::string& send_addr, const std::string& recv_addr)
    : store_(store),
      context_(1),
      send_socket_(context_, ZMQ_PUSH),
      recv_socket_(context_, ZMQ_PULL),
      async_func_(ConfUtil::get_isolation_mode() != "none" &&
                  ConfUtil::get_isolation_mode() != "l0" &&
                  ConfUtil::get_isolation_mode() != "L0") {
    send_socket_.bind(send_addr);
    recv_socket_.bind(recv_addr);
    spdlog::info("Server listening on {} for PUSH", send_addr);
    spdlog::info("Server listening on {} for PULL", recv_addr);
    spdlog::info("FUNC async execution path: {}", async_func_);
}

void ZMQServer::Start() {
#ifdef FAASPE_OFFLOAD
    offload::serve(store_, recv_socket_, send_socket_);
#elif defined(FAASPE_T4)
    // A single socket owner receives. A single L0 worker serializes all service,
    // including PING and GET/PUT. Do not count transport time as application queueing.
    if (async_func_) throw std::logic_error("T4 requires L0");
    struct Pending { zmq::message_t msg; Tick::time_point arrival; size_t depth; };
    std::deque<Pending> fifo;
    std::mutex mu;
    std::condition_variable changed;
    std::thread worker([&] {
        while (true) {
            std::unique_lock<std::mutex> lock(mu);
            changed.wait(lock, [&] { return !fifo.empty(); });
            auto job = std::move(fifo.front());
            fifo.pop_front();
            dispatched = Tick::now();
            received = job.arrival;
            ahead = job.depth;
            lock.unlock();
            changed.notify_one();
            HandleRequest(job.msg);
        }
    });
    while (true) {
        zmq::message_t msg;
        if (!recv_socket_.recv(msg)) std::terminate();
        const auto arrival = Tick::now();
        std::unique_lock<std::mutex> lock(mu);
        changed.wait(lock, [&] { return fifo.size() < 8192; });
        fifo.push_back({std::move(msg), arrival, fifo.size()});
        lock.unlock();
        changed.notify_one();
    }
#else
    while (true) {
        zmq::message_t request;
        auto rc = recv_socket_.recv(request, zmq::recv_flags::none);
        if (!rc) {
            std::cerr << "Failed to receive message!" << std::endl;
            return;  // or handle the error as appropriate
        }

        // Process the request based on the message content
        HandleRequest(request);
    }
#endif
}

void ZMQServer::HandleRequest(zmq::message_t& request) {
    Request request_wrapper;

    if (!request_wrapper.ParseFromArray(request.data(), request.size())) {
        std::cerr << "Failed to parse request" << std::endl;
        return;
    }

    // Check the type of the request and process accordingly
    switch (request_wrapper.reqtype()) {
        case Request::PING:
            ProcessPing(request_wrapper);
            break;
        case Request::PUT:
            ProcessPut(request_wrapper);
            break;
        case Request::GET:
            ProcessGet(request_wrapper);
            break;
        case Request::VALIDATE:
            ProcessValidate(request_wrapper);
            break;
        case Request::FUNC:
            ProcessFunc(request_wrapper);
            break;
        default:
            std::cerr << "Unknown request type" << std::endl;
            break;
    }
}

void ZMQServer::SendResponse(Response& response) {
#ifdef FAASPE_T4
    auto* trace = response.add_update_set();
    trace->set_key("t4-timing");
    trace->set_value(fmt::format("{} {} {} {}", ns(received), ns(dispatched)-ns(received),
                                  ns(Tick::now())-ns(dispatched), ahead));
#endif
    std::lock_guard<std::mutex> lock(send_mutex_);
    zmqutil::send_msg(response, send_socket_);
}

void ZMQServer::ProcessPing(const Request& request) {
    if (is_heartbeat_key(request.key())) {
        int64_t extra_load_us = parse_extra_load_us(request);
        if (extra_load_us > 0) {
            std::this_thread::sleep_for(std::chrono::microseconds(extra_load_us));
        }
        spdlog::debug(
            "Storage heartbeat key={} client={} requested_extra_load_us={}",
            request.key(),
            request.client_id(),
            extra_load_us);
        Response response;
        zmqutil::build_response(
            response,
            Response::NONE,
            request.key(),
            std::make_pair(std::to_string(extra_load_us), request.payload().version()),
            true,
            request.client_id());
        SendResponse(response);
        return;
    }

    Response response;
    response.set_key(request.key());

    std::string response_str;
    response.SerializeToString(&response_str);
    std::lock_guard<std::mutex> lock(send_mutex_);
    send_socket_.send(zmq::message_t(response_str.data(), response_str.size()), zmq::send_flags::none);
}

void ZMQServer::ProcessPut(Request& request) {
    // Store the data in the KVStore
    auto ret = store_.put(request.key(), {request.payload().value(), request.payload().version()});

    // Prepare a PutResponse message
    Response put_response;
    zmqutil::build_response(put_response, Response::PUT, request.key(), std::nullopt, ret, request.client_id());
    SendResponse(put_response);
}

void ZMQServer::ProcessGet(const Request& request) {
    bool found;
    auto value_with_version = store_.get(request.key(), found);
    int64_t object_size = found ? static_cast<int64_t>(get_value(value_with_version).size()) : -1;

    // Prepare the GetResponse message
    Response get_response;
    zmqutil::build_response(
        get_response,
        Response::GET,
        request.key(),
        value_with_version,
        found,
        request.client_id(),
        false,
        false,
        object_size);
    SendResponse(get_response);
}

void ZMQServer::ProcessValidate(const Request& request) {
    // Validate and commit if success
    auto read_set = zmqutil::convert_to_unordered_set(request.read_set());
    auto write_set = zmqutil::convert_to_unordered_set(request.write_set());
    KVVMap_t update_set;
    auto ret = store_.validate(read_set, write_set, update_set);

    // Prepare a Response message
    Response validate_response;
    zmqutil::build_response(validate_response, Response::VALIDATE, request.key(), std::nullopt, ret, request.client_id());
    if (!ret) {
        // If abort, return update set
        for (const auto& [key, value_version]: update_set) {
            auto* kvv_proto = validate_response.add_update_set();
            kvv_proto->set_key(key);
            kvv_proto->set_value(get_value(value_version));
            kvv_proto->set_version(get_version(value_version));
        }
    }
    SendResponse(validate_response);
}

void ZMQServer::ProcessFunc(const Request& request) {
    auto run_func = [this](std::string key, std::string params, std::string client_id) {
        auto ret = store_.func(key, params, client_id);
        Response func_response;
        zmqutil::build_response(func_response, Response::FUNC, key, std::nullopt, ret, client_id);
#ifdef FAASPE_T1
        if (key == "T1" && ret) func_response.mutable_payload()->set_value(replay::stats.encode());
#ifdef FAASPE_CHECKED
        if (key == "T1" && ret) func_response.mutable_payload()->set_version(replay::stats.crc);
#endif
#endif
        SendResponse(func_response);
    };
    if (async_func_) {
        std::thread(run_func, request.key(), request.payload().value(), request.client_id()).detach();
    } else {
        run_func(request.key(), request.payload().value(), request.client_id());
    }
}
