#include "pocket_dispatcher.h"

// Only adapt the native dispatcher to ctypes. Callers own buffers and supply lengths.
static PocketDispatcher dispatcher;
extern "C" int start() { return dispatcher.Initialize("10.10.1.2", 55210); }
extern "C" int directory(const char *name) { return dispatcher.MakeDir(name); }
extern "C" int put(const char *name, const char *data, int n) {
    return dispatcher.PutBuffer(data, n, name, false);
}
extern "C" int get(const char *name, char *data, int n) {
    return dispatcher.GetBuffer(data, n, name);
}
