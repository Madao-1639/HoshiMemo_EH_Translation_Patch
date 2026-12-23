/* 注入到游戏进程的宿主加载器 / 日志 / PostInit 触发。
 *
 * 本文件不链接 CRT，也不引用任何外部符号：所有 Win32 调用都通过
 * StubInit::api 传入的函数指针完成。构建时由 build_trigger.py 编译、
 * 链接成扁平位置无关镜像，再嵌入 Memoria.exe。
 */
#include <windows.h>
#include <stdint.h>
#include "plugin_host.h"
#include "hoshi_plugin.h"
#include "fd_host_config.h"

#define MAXP HOSHI_STUB_MAX_PLUGINS
#define THUNK_SIZE 32
#define LOG_BUF_SIZE 1536
#define MSG_BUF_SIZE 512

typedef struct PluginState {
    int (*init_fn)(const HoshiHostApi *);
    void (*post_fn)(void);
    int init_ok;
    const char *name;
} PluginState;

StubInit *g_init;                       /* trigger 在恢复主线程前写入 */
static HoshiHostApi g_apis[MAXP];
static PluginState g_plugins[MAXP];
static unsigned char g_thunks[MAXP][THUNK_SIZE];
static volatile uint32_t g_ready;
static volatile uint32_t g_post_started;

/* ---- 最小内存/字符串工具，避免编译器向 CRT 借符号 ---- */
void *memcpy(void *dst, const void *src, unsigned int n)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n--) *d++ = *s++;
    return dst;
}

void *memset(void *dst, int c, unsigned int n)
{
    unsigned char *d = (unsigned char *)dst;
    while (n--) *d++ = (unsigned char)c;
    return dst;
}

static char *put_str(char *p, char *end, const char *s)
{
    if (!s) s = "";
    while (*s && p < end) *p++ = *s++;
    return p;
}

static char *put_u32(char *p, char *end, uint32_t v)
{
    char tmp[12];
    unsigned n = 0;
    if (!v) tmp[n++] = '0';
    while (v && n < sizeof(tmp)) {
        tmp[n++] = (char)('0' + (v % 10u));
        v /= 10u;
    }
    while (n && p < end) *p++ = tmp[--n];
    return p;
}

static char *put_u32_pad2(char *p, char *end, uint32_t v)
{
    if (v < 10u && p < end) *p++ = '0';
    return put_u32(p, end, v);
}

static char *put_hex(char *p, char *end, uint32_t v)
{
    static const char hex[] = "0123456789ABCDEF";
    char tmp[12];
    unsigned n = 0;
    int i;
    if (!v) tmp[n++] = '0';
    while (v && n < sizeof(tmp)) {
        tmp[n++] = hex[v & 0xFu];
        v >>= 4;
    }
    for (i = (int)n - 1; i >= 0; --i)
        if (p < end) *p++ = tmp[i];
    return p;
}

static const char *level_name(int level)
{
    if (level == HOSHI_LOG_ERROR) return "ERROR";
    if (level == HOSHI_LOG_WARN) return "WARN";
    return "INFO";
}

/* level, plugin name, msg 都来自宿主或插件；任意线程可调用。 */
static void host_log_impl(int level, const char *msg, const char *name)
{
    char buf[LOG_BUF_SIZE];
    char *p = buf;
    char *end = buf + sizeof(buf) - 2;
    StubInit *init = g_init;
    SYSTEMTIME st;
    HANDLE h;
    DWORD written = 0;

    if (!init || !init->api.GetLocalTime) return;
    init->api.GetLocalTime(&st);
    p = put_u32(p, end, st.wYear); *p++ = '-';
    p = put_u32_pad2(p, end, st.wMonth); *p++ = '-';
    p = put_u32_pad2(p, end, st.wDay); *p++ = ' ';
    p = put_u32_pad2(p, end, st.wHour); *p++ = ':';
    p = put_u32_pad2(p, end, st.wMinute); *p++ = ':';
    p = put_u32_pad2(p, end, st.wSecond);
    p = put_str(p, end, " ["); p = put_str(p, end, level_name(level)); p = put_str(p, end, "] [");
    p = put_str(p, end, name ? name : "?");
    p = put_str(p, end, "] tid=");
    if (init->api.GetCurrentThreadId)
        p = put_u32(p, end, (uint32_t)init->api.GetCurrentThreadId());
    *p++ = ' ';
    p = put_str(p, end, msg ? msg : "");
    *p++ = '\n';
    if (p > end) p = end;

    h = init->api.CreateFileW(init->log_path, FILE_APPEND_DATA,
                              FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                              OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE || h == NULL) return;
    init->api.WriteFile(h, buf, (DWORD)(p - buf), &written, NULL);
    init->api.CloseHandle(h);
}

static void log_msg(int level, const char *name, const char *msg)
{
    host_log_impl(level, msg, name);
}

/* 为每个插件生成一个 log 闭包：把插件名压栈后调用 host_log_impl。 */
static void make_log_thunk(unsigned char *t, const char *name)
{
    uintptr_t fn = (uintptr_t)&host_log_impl;
    int32_t rel;
    unsigned p = 0;
    t[p++] = 0x55;                 /* push ebp */
    t[p++] = 0x89; t[p++] = 0xE5;  /* mov ebp, esp */
    t[p++] = 0x68;                 /* push imm32 name */
    *(uint32_t *)(t + p) = (uint32_t)(uintptr_t)name; p += 4;
    t[p++] = 0xFF; t[p++] = 0x75; t[p++] = 0x0C; /* push [ebp+0xC] msg */
    t[p++] = 0xFF; t[p++] = 0x75; t[p++] = 0x08; /* push [ebp+8] level */
    t[p++] = 0xE8;                 /* call host_log_impl */
    rel = (int32_t)(fn - ((uintptr_t)t + p + 4));
    *(int32_t *)(t + p) = rel; p += 4;
    t[p++] = 0x83; t[p++] = 0xC4; t[p++] = 0x0C; /* add esp, 12 */
    t[p++] = 0x5D;                 /* pop ebp */
    t[p++] = 0xC3;                 /* ret */
}

static uint32_t module_image_size(HMODULE h)
{
    unsigned char *m = (unsigned char *)h;
    uint32_t pe;
    if (!m || m[0] != 'M' || m[1] != 'Z') return 0;
    pe = *(uint32_t *)(m + 0x3C);
    if (pe < 0x40 || pe > 0x4000000u) return 0;
    if (*(uint32_t *)(m + pe) != 0x00004550u) return 0;
    return *(uint32_t *)(m + pe + 0x50);
}

/* 游戏主循环每帧调用；只有安装成功且 ready 时第一次接管。 */
__attribute__((thiscall)) void render_hook(void *self, int a, int b)
{
    typedef void (__thiscall *RenderFn)(void *, int, int);
    RenderFn orig;
    StubInit *init = g_init;

    if (!init) return;
    orig = (RenderFn)init->render_original;

    if (!g_ready) {
        orig(self, a, b);
        return;
    }
    if (!g_post_started) {
        DWORD old = 0, tmp = 0;
        uintptr_t site = (uintptr_t)init->exe_base + init->postinit_disp_rva;
        int restored = 0;
        g_post_started = 1;
        /* 先恢复原指令，再调用 PostInit。恢复失败时不得让插件看到
           仍指向宿主的调用点，跳过本次启动的 PostInit 分派。 */
        if (init->api.VirtualProtect((void *)site, 4, PAGE_EXECUTE_READWRITE, &old)) {
            *(volatile uint32_t *)site = init->postinit_orig_disp;
            init->api.FlushInstructionCache(init->api.GetCurrentProcess(),
                                            (void *)site, 4);
            init->api.VirtualProtect((void *)site, 4, old, &tmp);
            restored = 1;
            log_msg(HOSHI_LOG_INFO, "host", "PostInit trigger: call site restored");
        } else {
            DWORD err = init->api.GetLastError();
            char emsg[MSG_BUF_SIZE];
            char *p = emsg, *end = emsg + sizeof(emsg) - 1;
            p = put_str(p, end, "PostInit trigger: VirtualProtect failed err=");
            p = put_u32(p, end, (uint32_t)err);
            p = put_str(p, end, "; PostInit skipped");
            *p = 0;
            log_msg(HOSHI_LOG_ERROR, "host", emsg);
        }
        if (restored) {
            log_msg(HOSHI_LOG_INFO, "host", "PostInit begin");
            {
                unsigned i;
                for (i = 0; i < init->plugin_count && i < MAXP; ++i) {
                    if (g_plugins[i].init_ok && g_plugins[i].post_fn) {
                        log_msg(HOSHI_LOG_INFO, g_plugins[i].name, "PostInit begin");
                        g_plugins[i].post_fn();
                        log_msg(HOSHI_LOG_INFO, g_plugins[i].name, "PostInit done");
                    }
                }
            }
            log_msg(HOSHI_LOG_INFO, "host", "PostInit done");
        }
    }
    orig(self, a, b);
}

/* 注入线程入口：扫描结果由 trigger 传入，这里负责加载、Init。 */
void stub_entry(StubInit *init)
{
    unsigned i;
    char msg[MSG_BUF_SIZE];
    char *p;
    char *end;

    g_init = init;
    log_msg(HOSHI_LOG_INFO, "host", "plugin host entry");

    for (i = 0; i < init->plugin_count && i < MAXP; ++i) {
        const StubPluginEntry *e = &init->plugins[i];
        HMODULE h;
        FARPROC fi, fp;
        const char *name = e->name ? e->name : "?";
        int rc;
        DWORD err;

        if (!e->wpath) continue;
        log_msg(HOSHI_LOG_INFO, name, "enumerated plugin");
        h = init->api.LoadLibraryExW(e->wpath, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
        if (!h) {
            err = init->api.GetLastError();
            p = msg; end = msg + sizeof(msg) - 1;
            p = put_str(p, end, "LoadLibraryExW failed err=");
            p = put_u32(p, end, (uint32_t)err);
            *p = 0;
            log_msg(HOSHI_LOG_ERROR, name, msg);
            continue;
        }
        {
            char base_msg[MSG_BUF_SIZE];
            char *q = base_msg, *qe = base_msg + sizeof(base_msg) - 1;
            uint32_t sz = module_image_size(h);
            q = put_str(q, qe, "loaded base=0x");
            q = put_hex(q, qe, (uint32_t)(uintptr_t)h);
            q = put_str(q, qe, " size=0x");
            q = put_hex(q, qe, sz);
            *q = 0;
            log_msg(HOSHI_LOG_INFO, name, base_msg);
        }

        fi = init->api.GetProcAddress(h, "HoshiPlugin_Init");
        fp = init->api.GetProcAddress(h, "HoshiPlugin_PostInit");
        if (!fi || !fp) {
            if (!fi) log_msg(HOSHI_LOG_ERROR, name, "missing export HoshiPlugin_Init");
            if (!fp) log_msg(HOSHI_LOG_ERROR, name, "missing export HoshiPlugin_PostInit");
            continue;
        }

        g_plugins[i].name = name;
        g_plugins[i].init_fn = (int (*)(const HoshiHostApi *))fi;
        g_plugins[i].post_fn = (void (*)(void))fp;
        g_plugins[i].init_ok = 0;

        make_log_thunk(g_thunks[i], name);
        g_apis[i].abi_version = HOSHI_PLUGIN_ABI_VERSION;
        g_apis[i].struct_size = (uint32_t)sizeof(HoshiHostApi);
        g_apis[i].game_dir = init->game_dir;
        g_apis[i].exe_path = init->exe_path;
        g_apis[i].scn_path = init->scn_path;
        g_apis[i].exe_base = init->exe_base;
        g_apis[i].log = (void (*)(int, const char *))g_thunks[i];

        log_msg(HOSHI_LOG_INFO, name, "Init begin");
        rc = g_plugins[i].init_fn(&g_apis[i]);
        if (rc == 0) {
            g_plugins[i].init_ok = 1;
            log_msg(HOSHI_LOG_INFO, name, "Init returned 0");
        } else {
            g_plugins[i].post_fn = 0;
            p = msg; end = msg + sizeof(msg) - 1;
            p = put_str(p, end, "Init returned ");
            p = put_u32(p, end, (uint32_t)rc);
            p = put_str(p, end, " (PostInit skipped)");
            *p = 0;
            log_msg(HOSHI_LOG_ERROR, name, msg);
        }
    }

    g_ready = 1;
    log_msg(HOSHI_LOG_INFO, "host", "all Init finished; PostInit pending");
}

/* ===================== FD 直接改 EXE 的启动引导 =====================
 * 追加在 EXE 新节：PE 入口点先进入 host_boot_entry，解析 kernel32 API、
 * 扫描 plugin\*.plugin.dll、构造 StubInit，再创建加载线程并跳回原入口点。
 * 提前把 0x3F795 的 call rel32 指向本节的 render_hook，首帧恢复原指令后
 * 在主线程调用 PostInit。没有插件时直接恢复原 call 并跳回原入口点。
 */

#define FD_MAXP HOSHI_STUB_MAX_PLUGINS

typedef struct PluginRec {
    WCHAR wpath[MAX_PATH];
    WCHAR wname[MAX_PATH];
    char name_utf8[780];
} PluginRec;

static PluginRec g_recs[FD_MAXP];
static StubPluginEntry g_entries[FD_MAXP];
static StubInit g_host_init;
static WCHAR g_log_path[MAX_PATH];
static WCHAR g_game_dir_w[MAX_PATH];
static WCHAR g_exe_w[MAX_PATH];
static WCHAR g_scn_w[MAX_PATH];
static char g_game_u8[MAX_PATH * 4];
static char g_exe_u8[MAX_PATH * 4];
static char g_scn_u8[MAX_PATH * 4];
void *g_next_entry = (void *)(uintptr_t)FD_ORIGINAL_ENTRY_VA;

static int w32_len(const WCHAR *s)
{
    int n = 0;
    while (s && s[n]) ++n;
    return n;
}

static WCHAR w32_lower(WCHAR c)
{
    return (c >= 'A' && c <= 'Z') ? (WCHAR)(c + 32) : c;
}

static int w32_cmpi(const WCHAR *a, const WCHAR *b)
{
    int i = 0;
    for (;;) {
        WCHAR x = w32_lower(a[i]), y = w32_lower(b[i]);
        if (x != y) return x < y ? -1 : 1;
        if (!x) return 0;
        ++i;
    }
}

static void w32_copy(WCHAR *dst, const WCHAR *src, int cap)
{
    int i = 0;
    if (cap <= 0) return;
    while (src && src[i] && i + 1 < cap) {
        dst[i] = src[i];
        ++i;
    }
    dst[i] = 0;
}

static void w32_join3(WCHAR *out, int cap, const WCHAR *a, const WCHAR *b, const WCHAR *c)
{
    int n = 0, i;
    for (i = 0; a && a[i] && n + 1 < cap; ++i) out[n++] = a[i];
    if (b && n + 1 < cap) out[n++] = L'\\';
    for (i = 0; b && b[i] && n + 1 < cap; ++i) out[n++] = b[i];
    if (c && n + 1 < cap) out[n++] = L'\\';
    for (i = 0; c && c[i] && n + 1 < cap; ++i) out[n++] = c[i];
    out[n] = 0;
}

static void w32_join2(WCHAR *out, int cap, const WCHAR *a, const WCHAR *b)
{
    int n = 0, i;
    for (i = 0; a && a[i] && n + 1 < cap; ++i) out[n++] = a[i];
    if (b && n + 1 < cap) out[n++] = L'\\';
    for (i = 0; b && b[i] && n + 1 < cap; ++i) out[n++] = b[i];
    out[n] = 0;
}

static void to_utf8(const StubWinApi *api, const WCHAR *w, char *out, int cap)
{
    if (cap <= 0) return;
    out[0] = 0;
    if (!w || !*w) return;
    if (api->WideCharToMultiByte(CP_UTF8, 0, w, -1, out, cap, NULL, NULL) <= 0)
        out[0] = 0;
}

static BOOL is_plugin_name_w(const WCHAR *name)
{
    static const WCHAR suffix[] = L".plugin.dll";
    int n = w32_len(name);
    int s = 11;
    if (n < s) return FALSE;
    for (int i = 0; i < s; ++i)
        if (w32_lower(name[n - s + i]) != w32_lower(suffix[i])) return FALSE;
    return TRUE;
}

static int resolve_apis(StubWinApi *api)
{
    HMODULE (WINAPI *gmh_a)(LPCSTR) =
        (HMODULE (WINAPI *)(LPCSTR))(*(void **)(uintptr_t)FD_IAT_GetModuleHandleA);
    FARPROC (WINAPI *gp)(HMODULE, LPCSTR) =
        (FARPROC (WINAPI *)(HMODULE, LPCSTR))(*(void **)(uintptr_t)FD_IAT_GetProcAddress);
    HMODULE k32;
    if (!gmh_a || !gp) return 0;
    k32 = gmh_a("kernel32.dll");
    if (!k32) return 0;
#define RESOLVE(field, name, type) do { \
        FARPROC p = gp(k32, name); \
        if (!p) return 0; \
        api->field = (type)(void *)p; \
    } while (0)
    RESOLVE(CreateFileW, "CreateFileW",
            HANDLE (WINAPI *)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE));
    RESOLVE(WriteFile, "WriteFile", BOOL (WINAPI *)(HANDLE, LPCVOID, DWORD, LPDWORD, LPOVERLAPPED));
    RESOLVE(CloseHandle, "CloseHandle", BOOL (WINAPI *)(HANDLE));
    RESOLVE(GetLocalTime, "GetLocalTime", void (WINAPI *)(LPSYSTEMTIME));
    RESOLVE(LoadLibraryExW, "LoadLibraryExW", HMODULE (WINAPI *)(LPCWSTR, HANDLE, DWORD));
    RESOLVE(GetProcAddress, "GetProcAddress", FARPROC (WINAPI *)(HMODULE, LPCSTR));
    RESOLVE(VirtualProtect, "VirtualProtect", BOOL (WINAPI *)(LPVOID, SIZE_T, DWORD, PDWORD));
    RESOLVE(FlushInstructionCache, "FlushInstructionCache", BOOL (WINAPI *)(HANDLE, LPCVOID, SIZE_T));
    RESOLVE(GetCurrentProcess, "GetCurrentProcess", HANDLE (WINAPI *)(void));
    RESOLVE(GetCurrentThreadId, "GetCurrentThreadId", DWORD (WINAPI *)(void));
    RESOLVE(GetLastError, "GetLastError", DWORD (WINAPI *)(void));
    RESOLVE(GetModuleHandleW, "GetModuleHandleW", HMODULE (WINAPI *)(LPCWSTR));
    RESOLVE(GetModuleFileNameW, "GetModuleFileNameW", DWORD (WINAPI *)(HMODULE, LPWSTR, DWORD));
    RESOLVE(FindFirstFileW, "FindFirstFileW", HANDLE (WINAPI *)(LPCWSTR, WIN32_FIND_DATAW *));
    RESOLVE(FindNextFileW, "FindNextFileW", BOOL (WINAPI *)(HANDLE, WIN32_FIND_DATAW *));
    RESOLVE(FindClose, "FindClose", BOOL (WINAPI *)(HANDLE));
    RESOLVE(WideCharToMultiByte, "WideCharToMultiByte",
            int (WINAPI *)(UINT, DWORD, LPCWCH, int, LPSTR, int, LPCCH, LPBOOL));
    RESOLVE(CreateThread, "CreateThread",
            HANDLE (WINAPI *)(LPSECURITY_ATTRIBUTES, SIZE_T, LPTHREAD_START_ROUTINE, LPVOID, DWORD, LPDWORD));
#undef RESOLVE
    return 1;
}

static int scan_plugins(const StubWinApi *api, const WCHAR *game_dir)
{
    WCHAR pattern[MAX_PATH + 32];
    WIN32_FIND_DATAW fd;
    HANDLE h;
    int n = 0, i;
    w32_join2(pattern, (int)(sizeof pattern / sizeof pattern[0]), game_dir, L"plugin\\*.plugin.dll");
    h = api->FindFirstFileW(pattern, &fd);
    if (h == INVALID_HANDLE_VALUE) return 0;
    do {
        WCHAR full[MAX_PATH];
        int i, dup = 0;
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) continue;
        if (!is_plugin_name_w(fd.cFileName)) continue;
        w32_join3(full, MAX_PATH, game_dir, L"plugin", fd.cFileName);
        for (i = 0; i < n; ++i) {
            if (w32_cmpi(g_recs[i].wpath, full) == 0) {
                dup = 1;
                break;
            }
        }
        if (dup) continue;
        if (n >= FD_MAXP) break;
        w32_copy(g_recs[n].wpath, full, MAX_PATH);
        w32_copy(g_recs[n].wname, fd.cFileName, MAX_PATH);
        ++n;
    } while (api->FindNextFileW(h, &fd));
    api->FindClose(h);
    for (i = 1; i < n; ++i) {
        PluginRec tmp = g_recs[i];
        int j = i - 1;
        while (j >= 0 && w32_cmpi(g_recs[j].wname, tmp.wname) > 0) {
            g_recs[j + 1] = g_recs[j];
            --j;
        }
        g_recs[j + 1] = tmp;
    }
    for (i = 0; i < n; ++i) {
        to_utf8(api, g_recs[i].wname, g_recs[i].name_utf8, (int)sizeof g_recs[i].name_utf8);
        g_entries[i].wpath = g_recs[i].wpath;
        g_entries[i].name = g_recs[i].name_utf8;
    }
    return n;
}

static BOOL find_selected_script(const StubWinApi *api, const WCHAR *game_dir, WCHAR *out)
{
    WCHAR pattern[MAX_PATH];
    WIN32_FIND_DATAW fd;
    HANDLE h;
    w32_join2(pattern, MAX_PATH, game_dir, L"*.hcb");
    h = api->FindFirstFileW(pattern, &fd);
    if (h == INVALID_HANDLE_VALUE) return FALSE;
    w32_join2(out, MAX_PATH, game_dir, fd.cFileName);
    api->FindClose(h);
    return TRUE;
}

static void restore_postinit_call(const StubWinApi *api, uintptr_t base)
{
    DWORD old = 0;
    void *addr = (void *)(base + FD_POSTINIT_DISP_RVA);
    if (api->VirtualProtect(addr, 4, PAGE_EXECUTE_READWRITE, &old)) {
        *(volatile uint32_t *)addr = FD_POSTINIT_ORIG_DISP;
        api->FlushInstructionCache(api->GetCurrentProcess(), addr, 4);
        {
            DWORD tmp = 0;
            api->VirtualProtect(addr, 4, old, &tmp);
        }
    }
}

static DWORD WINAPI loader_thread(LPVOID arg)
{
    stub_entry((StubInit *)arg);
    return 0;
}

__attribute__((noinline)) void host_bootstrap(void)
{
    StubWinApi api;
    HMODULE self;
    uintptr_t base;
    int n;

    memset(&api, 0, sizeof api);
    if (!resolve_apis(&api)) {
        g_next_entry = (void *)(uintptr_t)FD_ORIGINAL_ENTRY_VA;
        return;
    }
    self = api.GetModuleHandleW(NULL);
    base = self ? (uintptr_t)self : (uintptr_t)(FD_ORIGINAL_ENTRY_VA - FD_ORIGINAL_ENTRY_RVA);
    g_next_entry = (void *)(base + FD_ORIGINAL_ENTRY_RVA);

    memset(&g_host_init, 0, sizeof g_host_init);
    g_game_u8[0] = g_exe_u8[0] = g_scn_u8[0] = 0;
    g_game_dir_w[0] = g_exe_w[0] = g_scn_w[0] = g_log_path[0] = 0;
    if (!api.GetModuleFileNameW(NULL, g_exe_w, MAX_PATH)) {
        g_next_entry = (void *)(uintptr_t)FD_ORIGINAL_ENTRY_VA;
        return;
    }
    w32_copy(g_game_dir_w, g_exe_w, MAX_PATH);
    {
        int p = w32_len(g_game_dir_w) - 1;
        while (p >= 0 && g_game_dir_w[p] != L'\\') --p;
        if (p > 0) g_game_dir_w[p] = 0;
        else { g_next_entry = (void *)(uintptr_t)FD_ORIGINAL_ENTRY_VA; return; }
    }
    to_utf8(&api, g_game_dir_w, g_game_u8, (int)sizeof g_game_u8);
    to_utf8(&api, g_exe_w, g_exe_u8, (int)sizeof g_exe_u8);
    if (!find_selected_script(&api, g_game_dir_w, g_scn_w)) g_scn_w[0] = 0;
    to_utf8(&api, g_scn_w, g_scn_u8, (int)sizeof g_scn_u8);
    n = scan_plugins(&api, g_game_dir_w);

    w32_join2(g_log_path, MAX_PATH, g_game_dir_w, L"hoshi_plugin.log");
    g_host_init.log_path = g_log_path;
    g_host_init.game_dir = g_game_u8;
    g_host_init.exe_path = g_exe_u8;
    g_host_init.scn_path = g_scn_u8;
    g_host_init.exe_base = base;
    g_host_init.render_original = base + FD_RENDER_TARGET_RVA;
    g_host_init.postinit_call_rva = FD_POSTINIT_CALL_RVA;
    g_host_init.postinit_disp_rva = FD_POSTINIT_DISP_RVA;
    g_host_init.postinit_orig_disp = FD_POSTINIT_ORIG_DISP;
    g_host_init.hook_valid = 0;
    g_host_init.plugin_count = (uint32_t)n;
    g_host_init.plugins = g_entries;
    g_host_init.api = api;
    g_init = &g_host_init;

    if (!n) {
        restore_postinit_call(&api, base);
        return;
    }

    {
        HANDLE h = api.CreateFileW(g_log_path, GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, CREATE_ALWAYS,
            FILE_ATTRIBUTE_NORMAL, NULL);
        if (h != INVALID_HANDLE_VALUE) api.CloseHandle(h);
    }
    g_host_init.hook_valid = 1;
    {
        HANDLE th = api.CreateThread(NULL, 0, loader_thread, &g_host_init, 0, NULL);
        if (th) api.CloseHandle(th);
        else stub_entry(&g_host_init);
    }
}

__attribute__((naked)) void host_boot_entry(void)
{
    __asm__ __volatile__(
        "pushfl\n\t"
        "pushal\n\t"
        "call _host_bootstrap\n\t"
        "popal\n\t"
        "popfl\n\t"
        "jmp *_g_next_entry\n\t"
    );
}
