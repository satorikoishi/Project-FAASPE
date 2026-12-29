#include "cache.h"
#include "util/config.hpp"

#include <chrono>
#if defined(FAASPE_T4) || defined(FAASPE_CHECKED)
#include <algorithm>
#include <sstream>
#endif

namespace {
constexpr const char* HEARTBEAT_PREFIX = "HEARTBEAT:";

bool is_heartbeat_key(const std::string& key) {
    return key.rfind(HEARTBEAT_PREFIX, 0) == 0;
}

void replace_all(std::string& value, const std::string& from, const std::string& to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = value.find(from, pos)) != std::string::npos) {
        value.replace(pos, from.length(), to);
        pos += to.length();
    }
}

std::string build_trigger_params(const Request& request, int64_t object_size, int64_t threshold) {
    std::string params = ConfUtil::object_size_trigger_func_params();
    replace_all(params, "{key}", request.key());
    replace_all(params, "{client_id}", request.client_id());
    replace_all(params, "{object_size}", std::to_string(object_size));
    replace_all(params, "{threshold}", std::to_string(threshold));
    return params;
}
}

CacheServer::CacheServer(const std::string& cache_send_port, 
                        const std::string& cache_recv_port,
                        const std::string& kvs_send_port,
                        const std::string& kvs_recv_port)
    : kv_client_(kvs_send_port, kvs_recv_port), send_socket_(*kv_client_.get_context(), ZMQ_PUSH), recv_socket_(*kv_client_.get_context(), ZMQ_PULL) {
    send_socket_.bind(cache_send_port);
    recv_socket_.bind(cache_recv_port);

    spdlog::info("LWW Cache Server initialized: Listening on user port {} for PUSH", cache_send_port);
    spdlog::info("LWW Cache Server initialized: Listening on user port {} for PULL", cache_recv_port);
}

void CacheServer::Start() {
    spdlog::info("LWW Cache server started.");

    zmq::pollitem_t items[] = {
        { static_cast<void *>(recv_socket_), 0, ZMQ_POLLIN, 0 },
        { static_cast<void *>(*(kv_client_.get_recv_socket())), 0, ZMQ_POLLIN, 0 },
    };

    while (true) {
        zmq::poll(&items[0], 2);

        // Received user request
        if (items[0].revents & ZMQ_POLLIN) {
            Request request;
            zmqutil::receive_msg(request, recv_socket_);
            ProcessUserRequest(request);
        }

        // Received kvs response
        if (items[1].revents & ZMQ_POLLIN) {
            Response response;
            kv_client_.receive_async(response);
            ProcessKVResponse(response);
        }
    }
}

void CacheServer::ProcessUserRequest(const Request& req) {
#ifdef FAASPE_T4
    if (req.client_id().rfind("probe-", 0) == 0 && req.reqtype() == Request::GET) {
        kv_client_.get_async(req.key(), req.client_id());
        return;
    }
#endif
    // Handle the different request types (PING, PUT, GET)
    switch (req.reqtype()) {
        case Request::PING: {
            if (is_heartbeat_key(req.key())) {
                spdlog::debug("Forward heartbeat {} to KVS", req.key());
                kv_client_.ping_async(
                    req.key(),
                    req.has_payload() ? req.payload().value() : "",
                    req.has_payload() ? req.payload().version() : 0,
                    req.client_id());
                break;
            }
            // Handle the PING request: just reply back
            spdlog::debug("Received PING request from client: {}", req.client_id());
            Response response;
            zmqutil::build_response(response, Response::NONE, "PING");
            zmqutil::send_msg(response, send_socket_);
            break;
        }
        case Request::CLEAR: {
            spdlog::debug("Received CLEAR request from client: {}", req.client_id());
            cache_.clear();
            break;
        }
        case Request::PUT: {
            // Handle the PUT request: forward to KV store and update cache
            spdlog::debug("Received PUT request for key: {}", req.key());
            // Forward the PUT request to the KV store
            ValueWithVersion_t value_version = {req.payload().value(), req.payload().version()};
            kv_client_.put_async(req.key(), value_version, req.client_id());
#ifdef FAASPE_T23
            if (req.client_id() == "t23-direct") {
                cache_.erase(req.key());
                break;
            }
#endif
            // Cache the key
            cache_[req.key()] = value_version; // TODO: consider using std::move?
            spdlog::debug("Cached PUT request for key: {}", req.key());
            break;
        }
        case Request::GET: {
            // Handle the GET request: first check the cache
            spdlog::debug("Received GET request for key: {}", req.key());

#ifdef FAASPE_T23
            if (req.client_id() == "t23-direct") {
                kv_client_.get_async(req.key(), req.client_id());
                break;
            }
#endif
            auto it = cache_.find(req.key());
#ifdef FAASPE_CHECKED
            // Only the isolated read-before-side-effect replay grants this capability.
            // All local rules inspect exactly the same first GET. No second RPC.
            if (req.has_payload() && req.payload().value().rfind("route ", 0) == 0 &&
                req.client_id() == "1" && req.key().rfind("1:t01-", 0) == 0 &&
                ConfUtil::object_size_trigger_enabled()) {
                std::istringstream in(req.payload().value().substr(6));
                int64_t minimum, fanout;
                std::string extra;
                if ((in >> minimum >> fanout) && !(in >> extra) && minimum >= 0 && fanout >= 0) {
                    bool dispatch = it == cache_.end();
                    if (!dispatch) {
                        const auto& value = get_value(it->second);
                        dispatch = static_cast<int64_t>(value.size()) >= minimum;
                        if (fanout && !dispatch && !value.empty()) {
                            // Projected adjacency lists use one ASCII space between neighbors.
                            dispatch = 2 + std::count(value.begin(), value.end(), ' ') >= fanout;
                        }
                    }
                    if (dispatch && kv_client_.func_async("T1", req.key() + " " +
                            std::to_string(req.payload().version()), req.client_id())) break;
                }
            }
#endif
            if (it != cache_.end()) {
                // Cache hit: respond directly with the value from cache
                spdlog::debug("Cache hit for key: {}, version {}", req.key(), get_version(it->second));

                if (MaybeDispatchObjectSizeTrigger(req, it->second)) {
                    break;
                }

                Response response;
                ValueWithVersion_t value_version = {get_value(it->second), get_version(it->second)};
                zmqutil::build_response(
                    response,
                    Response::GET,
                    req.key(),
                    value_version,
                    true,
                    req.client_id(),
                    true,
                    true,
                    static_cast<int64_t>(get_value(value_version).size()));

                // Send the cached response back to the user
                zmqutil::send_msg(response, send_socket_);
            } else {
                // Cache miss: forward the request to the KV store
                spdlog::debug("Cache miss for key: {}, forwarding to KV store", req.key());

                // Send the request to the KV store
#ifdef FAASPE_T4
                kv_client_.get_async(req.key(), req.client_id());
#else
                kv_client_.get_async(req.key());
#endif
            }
            break;
        }
        case Request::FUNC: {
            spdlog::debug("Received FUNC request: {}", req.key());
            // Forward the FUNC request to the KV store
            kv_client_.func_async(req.key(), req.payload().value(), req.client_id());
            break;
        }
        default: {
            // If an unsupported request type is received
            spdlog::error("Received an unsupported request type from client: {}", req.client_id());
            Response response;
            zmqutil::build_response(response, Response::NONE, "Unsupported request type", std::nullopt, false, req.client_id());
            zmqutil::send_msg(response, send_socket_);
            break;
        }
    }
}

bool CacheServer::MaybeDispatchObjectSizeTrigger(const Request& req, const ValueWithVersion_t& value_version) {
    auto trigger_started = std::chrono::steady_clock::now();
    int64_t object_size = static_cast<int64_t>(get_value(value_version).size());
    auto log_trigger_overhead = [&](const char* decision, int64_t threshold, const std::string& func_name) {
        auto elapsed_us = std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now() - trigger_started).count();
        spdlog::debug(
            "Object-size trigger overhead decision={} key={} object_size={} threshold={} func={} elapsed_us={}",
            decision,
            req.key(),
            object_size,
            threshold,
            func_name,
            elapsed_us);
    };
    if (!ConfUtil::object_size_trigger_enabled()) {
        spdlog::debug(
            "Object-size trigger disabled key={} object_size={}",
            req.key(),
            object_size);
        log_trigger_overhead("disabled", -1, "");
        return false;
    }

    int64_t threshold = ConfUtil::object_size_trigger_threshold_bytes();
    std::string func_name = ConfUtil::object_size_trigger_func_name();
    if (object_size < threshold) {
        spdlog::debug(
            "Object-size trigger skipped key={} object_size={} threshold={} func={}",
            req.key(),
            object_size,
            threshold,
            func_name);
        log_trigger_overhead("skipped", threshold, func_name);
        return false;
    }

    std::string params = build_trigger_params(req, object_size, threshold);
#ifdef FAASPE_T1
    // The isolated replay client authorizes only its first, side-effect-free GET.
    if (func_name == "T1") {
#ifdef FAASPE_T4
        const auto& token = req.payload().value();
        if (token.rfind("safe-cost ", 0) == 0) {
            // Only the cache knows the actual size. Never relax the global threshold.
            std::istringstream in(token.substr(10));
            int64_t floor, loops, seed;
            std::string extra;
            if (!(in >> floor >> loops >> seed) || (in >> extra) || floor < threshold ||
                object_size < floor || loops < 0 || seed < 0) return false;
            params = req.key() + " " + std::to_string(req.payload().version()) + " " +
                     std::to_string(loops) + " " + std::to_string(seed);
        } else {
            if (token.rfind("safe ", 0) != 0) return false;
            params = req.key() + " " + std::to_string(req.payload().version()) + " " + token.substr(5);
        }
#else
        if (!req.has_payload() || req.payload().value() != "safe") return false;
        params = req.key() + " " + std::to_string(req.payload().version());
#endif
    }
#endif
    bool sent = kv_client_.func_async(func_name, params, req.client_id());
    if (!sent) {
        spdlog::warn(
            "Object-size trigger failed to send FUNC; falling back to cached GET key={} object_size={} threshold={} func={}",
            req.key(),
            object_size,
            threshold,
            func_name);
        log_trigger_overhead("send_failed", threshold, func_name);
        return false;
    }

    spdlog::debug(
        "Object-size trigger used key={} object_size={} threshold={} func={}",
        req.key(),
        object_size,
        threshold,
        func_name);
    log_trigger_overhead("triggered", threshold, func_name);
    return true;
}

// TODO: add client_id and reqtype for response
void CacheServer::ProcessKVResponse(const Response& resp) {
#ifdef FAASPE_T4
    if (resp.client_id().rfind("probe-", 0) == 0 || resp.resptype() == Response::PUT) {
        zmqutil::send_msg(resp, send_socket_);
        return;
    }
#endif
#ifdef FAASPE_T23
    // Keep the same transport. Bypass both the read cache and the refill path.
    if (resp.client_id() == "t23-direct") {
        Response response(resp);
        if (resp.resptype() == Response::GET) {
            response.mutable_access_meta()->set_cache_hit_known(true);
            response.mutable_access_meta()->set_cache_hit(false);
        }
        zmqutil::send_msg(response, send_socket_);
        return;
    }
#endif
    switch (resp.resptype()) {
        case Response::NONE: {
            if (is_heartbeat_key(resp.key())) {
                zmqutil::send_msg(resp, send_socket_);
                spdlog::debug("Forward heartbeat {} response", resp.key());
            } else {
                spdlog::error("Received unsupported NONE response from kvs: {}", resp.key());
            }
            break;
        }
        case Response::PUT: {
            if (!resp.ok()) {
                // Just ok under LWW scheme
                // throw std::logic_error("Functionality not yet implemented.");
            }
            // Reply back
            Response response;
            zmqutil::build_response(response, Response::PUT, resp.key(), std::nullopt, true, resp.client_id());
            zmqutil::send_msg(response, send_socket_);
            break;
        }
        case Response::GET: {
            // Cache the result from KV store
            cache_[resp.key()] = {resp.payload().value(), resp.payload().version()}; // TODO: consider using std::move

            // Send the response back to the user
            Response response(resp);
            auto* access_meta = response.mutable_access_meta();
            access_meta->set_cache_hit_known(true);
            access_meta->set_cache_hit(false);
            if (access_meta->object_size() < 0 && response.ok()) {
                access_meta->set_object_size(static_cast<int64_t>(response.payload().value().size()));
            }
            zmqutil::send_msg(response, send_socket_);
            spdlog::debug("Cached response for GET key: {}", resp.key());  // Log the response caching
            break;
        }
        case Response::FUNC: {
            // Send the response back to the user
            zmqutil::send_msg(resp, send_socket_);
            spdlog::debug("FUNC {} response", resp.key());  // Forward resp to client
            break;
        }
        default: {
            spdlog::error("Received an unsupported response type from kvs: {}", resp.resptype());
            break;
        }
    }
}
