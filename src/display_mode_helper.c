/*
 * display_mode_helper.c
 *
 * Universal macOS display inventory, enable/disable, and native layout helper.
 * Compiles with standard Xcode Command Line Tools (no third-party packages or
 * private framework .tbd stubs required).
 *
 * Commands:
 *   display_mode_helper list [candidate_id_or_uuid ...]
 *   display_mode_helper enable  id:vendor:model:serial ...
 *   display_mode_helper disable id:vendor:model:serial ...
 *   display_mode_helper layout  id:vendor:model:serial:width:height:hz:depth:scaling:x:y:rotation ...
 */

#include <ApplicationServices/ApplicationServices.h>
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <math.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern CFUUIDRef CGDisplayCreateUUIDFromDisplayID(CGDirectDisplayID display);
extern CGDirectDisplayID CGDisplayGetDisplayIDFromUUID(CFUUIDRef uuid);

typedef struct {
    uint32_t mode;
    uint32_t flags;
    uint32_t width;
    uint32_t height;
    uint32_t depth;
    uint8_t reserved_a[170];
    uint16_t freq;
    uint8_t reserved_b[16];
    float density;
} CGSDisplayModeDescription;

typedef CGError (*fn_CGSConfigureDisplayEnabled)(CGDisplayConfigRef, CGDirectDisplayID, bool);
typedef CGError (*fn_CGSGetCurrentDisplayMode)(CGDirectDisplayID, int *);
typedef CGError (*fn_CGSGetNumberOfDisplayModes)(CGDirectDisplayID, int *);
typedef CGError (*fn_CGSGetDisplayModeDescriptionOfLength)(CGDirectDisplayID, int, CGSDisplayModeDescription *, int);
typedef CGError (*fn_CGSConfigureDisplayMode)(CGDisplayConfigRef, CGDirectDisplayID, int);
typedef CFDictionaryRef (*fn_CoreDisplayCreateInfo)(CGDirectDisplayID);

typedef struct {
    fn_CGSConfigureDisplayEnabled configureEnabled;
    fn_CGSGetCurrentDisplayMode getCurrentMode;
    fn_CGSGetNumberOfDisplayModes getModeCount;
    fn_CGSGetDisplayModeDescriptionOfLength getModeDesc;
    fn_CGSConfigureDisplayMode configureMode;
    fn_CoreDisplayCreateInfo createInfoDict;
    Class mpDisplayClass;
} PrivateAPIs;

static PrivateAPIs g_api = {0};

static void load_private_apis(void) {
    void *sl = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY);
    if (sl) {
        g_api.configureEnabled = (fn_CGSConfigureDisplayEnabled)dlsym(sl, "CGSConfigureDisplayEnabled");
        g_api.getCurrentMode = (fn_CGSGetCurrentDisplayMode)dlsym(sl, "CGSGetCurrentDisplayMode");
        g_api.getModeCount = (fn_CGSGetNumberOfDisplayModes)dlsym(sl, "CGSGetNumberOfDisplayModes");
        g_api.getModeDesc = (fn_CGSGetDisplayModeDescriptionOfLength)dlsym(sl, "CGSGetDisplayModeDescriptionOfLength");
        g_api.configureMode = (fn_CGSConfigureDisplayMode)dlsym(sl, "CGSConfigureDisplayMode");
    }
    void *cd = dlopen("/System/Library/Frameworks/CoreDisplay.framework/CoreDisplay", RTLD_LAZY);
    if (cd) {
        g_api.createInfoDict = (fn_CoreDisplayCreateInfo)dlsym(cd, "CoreDisplay_DisplayCreateInfoDictionary");
    }
    dlopen("/System/Library/PrivateFrameworks/MonitorPanel.framework/MonitorPanel", RTLD_LAZY);
    g_api.mpDisplayClass = objc_getClass("MPDisplay");
}

static bool is_valid_display(CGDirectDisplayID id) {
    if (id == 0) return false;
    CGRect r = CGDisplayBounds(id);
    uint32_t on = CGDisplayIsOnline(id);
    uint32_t main_d = CGDisplayIsMain(id);
    return on <= 1 && main_d <= 1 && r.size.width > 0 && r.size.height > 0;
}

static int normalize_rotation(double deg) {
    int r = ((int)llround(deg)) % 360;
    if (r < 0) r += 360;
    if (r >= 45 && r < 135) return 90;
    if (r >= 135 && r < 225) return 180;
    if (r >= 225 && r < 315) return 270;
    return 0;
}

static void get_display_uuid(CGDirectDisplayID id, char *buf, size_t sz) {
    buf[0] = '\0';
    CFUUIDRef u = CGDisplayCreateUUIDFromDisplayID(id);
    if (!u) return;
    CFStringRef s = CFUUIDCreateString(NULL, u);
    if (s) {
        CFStringGetCString(s, buf, (CFIndex)sz, kCFStringEncodingUTF8);
        CFRelease(s);
    }
    CFRelease(u);
}

static void get_display_name(CGDirectDisplayID id, char *buf, size_t sz) {
    buf[0] = '\0';
    if (g_api.createInfoDict) {
        CFDictionaryRef info = g_api.createInfoDict(id);
        if (info) {
            CFDictionaryRef names = CFDictionaryGetValue(info, CFSTR("DisplayProductName"));
            if (names && CFGetTypeID(names) == CFDictionaryGetTypeID()) {
                CFStringRef chosen = CFDictionaryGetValue(names, CFSTR("en_US"));
                if (!chosen) chosen = CFDictionaryGetValue(names, CFSTR("zh_CN"));
                if (!chosen) {
                    CFIndex cnt = CFDictionaryGetCount(names);
                    if (cnt > 0 && cnt <= 64) {
                        const void *vals[64];
                        CFDictionaryGetKeysAndValues(names, NULL, vals);
                        chosen = (CFStringRef)vals[0];
                    }
                }
                if (chosen && CFGetTypeID(chosen) == CFStringGetTypeID()) {
                    CFStringGetCString(chosen, buf, (CFIndex)sz, kCFStringEncodingUTF8);
                }
            }
            CFRelease(info);
        }
    }
    if (buf[0] == '\0') {
        if (CGDisplayIsBuiltin(id)) {
            snprintf(buf, sz, "Built-in Display");
        } else {
            snprintf(buf, sz, "Display %u", (unsigned)id);
        }
    }
}

static void print_json_escaped(const char *s) {
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        switch (*p) {
            case '"':  fputs("\\\"", stdout); break;
            case '\\': fputs("\\\\", stdout); break;
            case '\b': fputs("\\b", stdout); break;
            case '\f': fputs("\\f", stdout); break;
            case '\n': fputs("\\n", stdout); break;
            case '\r': fputs("\\r", stdout); break;
            case '\t': fputs("\\t", stdout); break;
            default:
                if (*p < 0x20) {
                    printf("\\u%04x", (unsigned)*p);
                } else {
                    putchar(*p);
                }
                break;
        }
    }
    putchar('"');
}

static void add_unique_id(CGDirectDisplayID *list, size_t *count, size_t cap, CGDirectDisplayID id) {
    if (id == 0 || *count >= cap) return;
    for (size_t i = 0; i < *count; i++) {
        if (list[i] == id) return;
    }
    list[(*count)++] = id;
}

static int cmd_list(int argc, char **argv) {
    CGDirectDisplayID online[128];
    CGDisplayCount n = 0;
    CGError e = CGGetOnlineDisplayList(128, online, &n);
    if (e != kCGErrorSuccess || n == 0) {
        fprintf(stderr, "Cannot enumerate online displays: %d\n", e);
        return 2;
    }

    CGDirectDisplayID ids[1536];
    size_t count = 0;
    /* Scan low display IDs used by macOS WindowServer for offline panels. */
    for (unsigned i = 1; i <= 1024; i++) {
        add_unique_id(ids, &count, 1536, (CGDirectDisplayID)i);
    }
    /* Include all currently online IDs (including > 1024). */
    for (CGDisplayCount i = 0; i < n; i++) {
        add_unique_id(ids, &count, 1536, online[i]);
    }
    /* Probe optional candidate IDs or persistent UUIDs from saved state. */
    for (int a = 2; a < argc; a++) {
        const char *arg = argv[a];
        if (!arg || !arg[0]) continue;
        char *endp = NULL;
        unsigned long num = strtoul(arg, &endp, 10);
        if (endp && *endp == '\0' && num > 0 && num <= UINT32_MAX) {
            add_unique_id(ids, &count, 1536, (CGDirectDisplayID)num);
        } else {
            CFStringRef cs = CFStringCreateWithCString(NULL, arg, kCFStringEncodingUTF8);
            if (cs) {
                CFUUIDRef u = CFUUIDCreateFromString(NULL, cs);
                if (u) {
                    CGDirectDisplayID resolved = CGDisplayGetDisplayIDFromUUID(u);
                    if (resolved != 0) {
                        add_unique_id(ids, &count, 1536, resolved);
                    }
                    CFRelease(u);
                }
                CFRelease(cs);
            }
        }
    }

    putchar('[');
    int first = 1;
    for (size_t k = 0; k < count; k++) {
        CGDirectDisplayID id = ids[k];
        if (!is_valid_display(id)) continue;

        char uuid[128] = "";
        char name[256] = "";
        get_display_uuid(id, uuid, sizeof(uuid));
        get_display_name(id, name, sizeof(name));

        CGRect r = CGDisplayBounds(id);
        int width = (int)llround(r.size.width);
        int height = (int)llround(r.size.height);
        int pixel_w = width;
        int pixel_h = height;
        int hz = 0;
        int depth = 0;
        int scaling = 0;

        if (CGDisplayIsOnline(id)) {
            CGDisplayModeRef pubMode = CGDisplayCopyDisplayMode(id);
            if (pubMode) {
                pixel_w = (int)CGDisplayModeGetPixelWidth(pubMode);
                pixel_h = (int)CGDisplayModeGetPixelHeight(pubMode);
                double pubHz = CGDisplayModeGetRefreshRate(pubMode);
                if (pubHz > 0) hz = (int)llround(pubHz);
                if (pixel_w > width || pixel_h > height) scaling = 1;
                CGDisplayModeRelease(pubMode);
            }
            if (g_api.getCurrentMode && g_api.getModeDesc) {
                int modeNum = -1;
                CGSDisplayModeDescription desc;
                memset(&desc, 0, sizeof(desc));
                if (g_api.getCurrentMode(id, &modeNum) == kCGErrorSuccess && modeNum >= 0 &&
                    g_api.getModeDesc(id, modeNum, &desc, (int)sizeof(desc)) == kCGErrorSuccess) {
                    if (desc.width > 0 && desc.height > 0) {
                        width = (int)desc.width;
                        height = (int)desc.height;
                    }
                    if (desc.freq > 0) hz = (int)desc.freq;
                    if (desc.depth > 0) depth = (int)desc.depth;
                    scaling = (desc.density > 1.01f || pixel_w > width) ? 1 : 0;
                }
            }
        }

        CGDirectDisplayID mirror_of = CGDisplayMirrorsDisplay(id);
        if (mirror_of == kCGNullDirectDisplay) mirror_of = 0;

        if (!first) putchar(',');
        first = 0;
        printf("{\"id\":%u,\"uuid\":", (unsigned)id);
        print_json_escaped(uuid);
        fputs(",\"name\":", stdout);
        print_json_escaped(name);
        printf(",\"vendor\":%u,\"model\":%u,\"serial\":%u,\"builtin\":%u,"
               "\"online\":%u,\"active\":%u,\"main\":%u,\"mirror_of\":%u,"
               "\"x\":%d,\"y\":%d,\"width\":%d,\"height\":%d,"
               "\"pixel_width\":%d,\"pixel_height\":%d,"
               "\"hz\":%d,\"depth\":%d,\"scaling\":%d,\"rotation\":%d}",
               (unsigned)CGDisplayVendorNumber(id),
               (unsigned)CGDisplayModelNumber(id),
               (unsigned)CGDisplaySerialNumber(id),
               (unsigned)(CGDisplayIsBuiltin(id) ? 1 : 0),
               (unsigned)(CGDisplayIsOnline(id) ? 1 : 0),
               (unsigned)(CGDisplayIsActive(id) ? 1 : 0),
               (unsigned)(CGDisplayIsMain(id) ? 1 : 0),
               (unsigned)mirror_of,
               (int)llround(r.origin.x),
               (int)llround(r.origin.y),
               width,
               height,
               pixel_w,
               pixel_h,
               hz,
               depth,
               scaling,
               normalize_rotation(CGDisplayRotation(id)));
    }
    puts("]");
    return 0;
}

static int cmd_toggle_enabled(bool enable, int argc, char **argv) {
    if (!g_api.configureEnabled) {
        fprintf(stderr, "SkyLight CGSConfigureDisplayEnabled is unavailable on this macOS version.\n");
        return 7;
    }
    if (argc < 3 || argc > 34) {
        fprintf(stderr, "Usage: display_mode_helper enable|disable id:vendor:model:serial ...\n");
        return 1;
    }
    CGDirectDisplayID ids[32];
    int used = 0;
    for (int i = 2; i < argc; i++) {
        unsigned id = 0, v = 0, m = 0, s = 0;
        char extra = '\0';
        if (sscanf(argv[i], "%u:%u:%u:%u%c", &id, &v, &m, &s, &extra) != 4 ||
            !is_valid_display(id) ||
            CGDisplayIsMain(id) ||
            CGDisplayVendorNumber(id) != v ||
            CGDisplayModelNumber(id) != m ||
            CGDisplaySerialNumber(id) != s) {
            fprintf(stderr, "Display identity changed or target is main; refusing %s\n", argv[i]);
            return 3;
        }
        if ((bool)CGDisplayIsOnline(id) == enable) continue;
        for (int j = 0; j < used; j++) {
            if (ids[j] == id) {
                fprintf(stderr, "Duplicate target %u\n", id);
                return 3;
            }
        }
        ids[used++] = id;
    }
    if (used == 0) return 0;

    CGDisplayConfigRef config = NULL;
    CGError e = CGBeginDisplayConfiguration(&config);
    if (e != kCGErrorSuccess) {
        fprintf(stderr, "Begin display configuration failed: %d\n", e);
        return 4;
    }
    for (int i = 0; i < used; i++) {
        e = g_api.configureEnabled(config, ids[i], enable);
        if (e != kCGErrorSuccess) {
            CGCancelDisplayConfiguration(config);
            fprintf(stderr, "Configure display %u failed: %d\n", (unsigned)ids[i], e);
            return 5;
        }
    }
    e = CGCompleteDisplayConfiguration(config, kCGConfigurePermanently);
    if (e != kCGErrorSuccess) {
        fprintf(stderr, "Commit display configuration failed: %d\n", e);
        return 6;
    }
    return 0;
}

typedef struct {
    CGDirectDisplayID id;
    unsigned vendor;
    unsigned model;
    unsigned serial;
    int width;
    int height;
    int hz;
    int depth;
    int scaling;
    int x;
    int y;
    int rotation;
} LayoutSpec;

static int find_best_mode(CGDirectDisplayID id, const LayoutSpec *spec) {
    if (!g_api.getModeCount || !g_api.getModeDesc) return -1;
    int cnt = 0;
    if (g_api.getModeCount(id, &cnt) != kCGErrorSuccess || cnt <= 0) return -1;

    int best_mode = -1;
    int best_tier = 0;
    int best_hz_diff = 999999;

    for (int idx = 0; idx < cnt; idx++) {
        CGSDisplayModeDescription md;
        memset(&md, 0, sizeof(md));
        if (g_api.getModeDesc(id, idx, &md, (int)sizeof(md)) != kCGErrorSuccess) continue;
        if ((int)md.width != spec->width || (int)md.height != spec->height) continue;

        int md_scaling = (md.density > 1.01f) ? 1 : 0;
        bool scale_ok = (spec->scaling < 0) || (md_scaling == spec->scaling);
        bool hz_ok = (spec->hz <= 0) || (abs((int)md.freq - spec->hz) <= 1);
        bool depth_ok = (spec->depth <= 0) || ((int)md.depth == spec->depth);

        int tier = 1;
        if (scale_ok && hz_ok && depth_ok) tier = 4;
        else if (scale_ok && hz_ok) tier = 3;
        else if (scale_ok) tier = 2;

        int hz_diff = (spec->hz > 0) ? abs((int)md.freq - spec->hz) : -(int)md.freq;
        if (tier > best_tier || (tier == best_tier && hz_diff < best_hz_diff)) {
            best_tier = tier;
            best_hz_diff = hz_diff;
            best_mode = (int)md.mode;
        }
    }
    return best_mode;
}

static bool set_display_rotation_if_needed(CGDirectDisplayID disp_id, int target_rot) {
    int cur_rot = normalize_rotation(CGDisplayRotation(disp_id));
    if (cur_rot == target_rot) return true;
    if (!g_api.mpDisplayClass) return false;

    id obj = ((id (*)(id, SEL))objc_msgSend)((id)g_api.mpDisplayClass, sel_registerName("alloc"));
    if (!obj) return false;
    obj = ((id (*)(id, SEL, int))objc_msgSend)(obj, sel_registerName("initWithCGSDisplayID:"), (int)disp_id);
    if (!obj) return false;

    SEL setSel = sel_registerName("setOrientation:");
    ((void (*)(id, SEL, int))objc_msgSend)(obj, setSel, target_rot);
    ((void (*)(id, SEL))objc_msgSend)(obj, sel_registerName("release"));
    return true;
}

static int cmd_layout(int argc, char **argv) {
    if (argc < 3 || argc > 34) {
        fprintf(stderr, "Usage: display_mode_helper layout id:vendor:model:serial:w:h:hz:depth:scaling:x:y:rot ...\n");
        return 1;
    }
    LayoutSpec specs[32];
    int count = 0;

    for (int i = 2; i < argc; i++) {
        LayoutSpec sp;
        memset(&sp, 0, sizeof(sp));
        unsigned id = 0;
        char extra = '\0';
        if (sscanf(argv[i], "%u:%u:%u:%u:%d:%d:%d:%d:%d:%d:%d:%d%c",
                   &id, &sp.vendor, &sp.model, &sp.serial,
                   &sp.width, &sp.height, &sp.hz, &sp.depth, &sp.scaling,
                   &sp.x, &sp.y, &sp.rotation, &extra) != 12) {
            fprintf(stderr, "Invalid layout spec: %s\n", argv[i]);
            return 1;
        }
        sp.id = (CGDirectDisplayID)id;
        sp.rotation = normalize_rotation((double)sp.rotation);
        if (!is_valid_display(sp.id) || !CGDisplayIsOnline(sp.id) ||
            CGDisplayVendorNumber(sp.id) != sp.vendor ||
            CGDisplayModelNumber(sp.id) != sp.model ||
            CGDisplaySerialNumber(sp.id) != sp.serial) {
            fprintf(stderr, "Display identity mismatch or offline in layout; refusing %s\n", argv[i]);
            return 3;
        }
        specs[count++] = sp;
    }

    /* Step 1: Apply rotation changes first (changes logical mode dimensions for 90/270). */
    for (int i = 0; i < count; i++) {
        if (!set_display_rotation_if_needed(specs[i].id, specs[i].rotation)) {
            fprintf(stderr, "Failed to change rotation for display %u to %d\n",
                    (unsigned)specs[i].id, specs[i].rotation);
            return 8;
        }
    }

    /* Step 2: Apply unmirroring, display modes, and display origins atomically. */
    CGDisplayConfigRef config = NULL;
    CGError e = CGBeginDisplayConfiguration(&config);
    if (e != kCGErrorSuccess) {
        fprintf(stderr, "Begin layout configuration failed: %d\n", e);
        return 4;
    }

    int changes = 0;
    for (int i = 0; i < count; i++) {
        const LayoutSpec *sp = &specs[i];
        if (CGDisplayMirrorsDisplay(sp->id) != kCGNullDirectDisplay) {
            e = CGConfigureDisplayMirrorOfDisplay(config, sp->id, kCGNullDirectDisplay);
            if (e != kCGErrorSuccess) {
                CGCancelDisplayConfiguration(config);
                fprintf(stderr, "Unmirror display %u failed: %d\n", (unsigned)sp->id, e);
                return 5;
            }
            changes++;
        }

        if (g_api.configureMode && g_api.getCurrentMode && sp->width > 0 && sp->height > 0) {
            int cur_mode = -1;
            g_api.getCurrentMode(sp->id, &cur_mode);
            int target_mode = find_best_mode(sp->id, sp);
            if (target_mode >= 0 && target_mode != cur_mode) {
                e = g_api.configureMode(config, sp->id, target_mode);
                if (e != kCGErrorSuccess) {
                    CGCancelDisplayConfiguration(config);
                    fprintf(stderr, "Configure mode %d on display %u failed: %d\n",
                            target_mode, (unsigned)sp->id, e);
                    return 5;
                }
                changes++;
            }
        }

        CGRect bounds = CGDisplayBounds(sp->id);
        int cur_x = (int)llround(bounds.origin.x);
        int cur_y = (int)llround(bounds.origin.y);
        if (cur_x != sp->x || cur_y != sp->y) {
            e = CGConfigureDisplayOrigin(config, sp->id, sp->x, sp->y);
            if (e != kCGErrorSuccess) {
                CGCancelDisplayConfiguration(config);
                fprintf(stderr, "Configure origin (%d,%d) on display %u failed: %d\n",
                        sp->x, sp->y, (unsigned)sp->id, e);
                return 5;
            }
            changes++;
        }
    }

    if (changes == 0) {
        CGCancelDisplayConfiguration(config);
        return 0;
    }

    e = CGCompleteDisplayConfiguration(config, kCGConfigurePermanently);
    if (e != kCGErrorSuccess) {
        fprintf(stderr, "Commit layout configuration failed: %d\n", e);
        return 6;
    }
    return 0;
}

int main(int argc, char **argv) {
    load_private_apis();
    if (argc >= 2 && strcmp(argv[1], "list") == 0) {
        return cmd_list(argc, argv);
    }
    if (argc >= 3 && strcmp(argv[1], "enable") == 0) {
        return cmd_toggle_enabled(true, argc, argv);
    }
    if (argc >= 3 && strcmp(argv[1], "disable") == 0) {
        return cmd_toggle_enabled(false, argc, argv);
    }
    if (argc >= 3 && strcmp(argv[1], "layout") == 0) {
        return cmd_layout(argc, argv);
    }
    fprintf(stderr,
            "Usage:\n"
            "  display_mode_helper list [candidate_id_or_uuid ...]\n"
            "  display_mode_helper enable|disable id:vendor:model:serial ...\n"
            "  display_mode_helper layout id:vendor:model:serial:w:h:hz:depth:scaling:x:y:rot ...\n");
    return 1;
}
