// Startup ordering for Dolphin's native Real Wii Remote input on a Mayflash bar.
// One state per HID handle. The scanner can hand off to different reader and
// writer threads. Leave all movement, extension payloads and buttons untouched.
#pragma once
#include <stdatomic.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>

enum bar_response { BAR_IDLE, BAR_WAITING, BAR_DETACHED, BAR_ATTACHED };

struct bar_startup {
    _Atomic uint64_t deadline;  // 0 before initialization, 1 once finished
    uint64_t settle_until;     // Only the writer uses this.
    atomic_uchar rumble;
    atomic_int response;
    int mayflash;  // Writer only. Remains valid after the startup deadline.
    int deferred;  // Only the reader accesses this flag.
};

static void bar_init(struct bar_startup *bar)
{
    atomic_init(&bar->deadline, 0);
    atomic_init(&bar->rumble, 0);
    atomic_init(&bar->response, BAR_IDLE);
    bar->mayflash = 0;
    bar->settle_until = 0;
    bar->deferred = 0;
}

static uint64_t bar_now(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

// Allow the extension to settle before the initial follow-up commands.
// Never delay buttons, LEDs, movement reports or ordinary gameplay.
static void bar_pace(struct bar_startup *bar, const unsigned char *report, size_t size)
{
    if (!bar->settle_until || size < 7 || (report[1] & 0xfe) != 4 ||
        report[2] != 0xa4 || report[3] != 0)
        return;
    if (bar_now() >= bar->settle_until) {
        bar->settle_until = 0;
        return;
    }
    if (report[0] == 0x17 || (report[0] == 0x16 && report[4] == 0xfb))
        nanosleep(&(const struct timespec){.tv_nsec = 30000000L}, NULL);
}

static void bar_write(struct bar_startup *bar, hid_device *device,
                      const unsigned char *report, size_t size)
{
    const uint64_t deadline = atomic_load(&bar->deadline);
    if (deadline == 1 || size < 2)
        return;

    // Dolphin initializes the extension on an open handle before checking
    // for a Balance Board. Only begin once, never during ordinary play.
    if (!deadline) {
        static const unsigned char init[] = {0x16, 0x04, 0xa4, 0, 0xf0, 1, 0x55};
        if (size < sizeof init || memcmp(report, init, sizeof init))
            return;
        const struct hid_device_info *info = hid_get_device_info(device);
        if (!info || info->bus_type != HID_API_BUS_USB || info->vendor_id != 0x057e ||
            info->product_id != 0x0306 || !info->product_string ||
            wcscmp(info->product_string, L"Mayflash Wiimote PC Adapter")) {
            atomic_store(&bar->deadline, 1);
            return;
        }
        bar->mayflash = 1;
        const uint64_t now = bar_now();
        atomic_store(&bar->deadline, now + 3000);
        bar->settle_until = now + 5000;
    }
    atomic_store(&bar->rumble, report[1] & 1);
    // A native MotionPlus activation causes its own extension status change.
    if (size >= 7 && report[0] == 0x16 && (report[1] & 0xfe) == 4 &&
        report[2] == 0xa6 && report[3] == 0 && report[4] == 0xfe && report[5] == 1) {
        atomic_store(&bar->deadline, 1);
        bar->settle_until = 0;
    }
}

// The bar sometimes sends the extension transition but loses the separate
// write ACK. Without it Dolphin never receives the game's next command.
// Wait only on the writer thread and keep the original rumble and padding.
static ssize_t bar_send(struct bar_startup *bar, hid_device *device, int fd,
                        const unsigned char *report, size_t size)
{
    int expected = BAR_IDLE;
    if (bar->mayflash && size >= 7 && size <= 22 && report[0] == 0x16 &&
        (report[1] & 0xfe) == 4 && report[2] == 0xa6 && !report[3] && report[5] == 1) {
        if (report[4] == 0xf0 && report[6] == 0x55)
            expected = BAR_DETACHED;
        if (report[4] == 0xfe && report[6] == 5)  // MotionPlus with Nunchuk
            expected = BAR_ATTACHED;
    }
    if (expected != BAR_IDLE)
        atomic_store(&bar->response, BAR_WAITING);
    const ssize_t sent = write(fd, report, size);
    if (sent >= 0 && (size_t)sent == size)
        bar_write(bar, device, report, size);
    if (expected == BAR_IDLE)
        return sent;
    if (sent != (ssize_t)size) {
        atomic_store(&bar->response, BAR_IDLE);
        return sent;
    }
    // A real reply, including a negative ACK, cancels the retry. Only the
    // expected status transition without an ACK permits one identical write.
    for (int i = 0; i < 60 && atomic_load(&bar->response) != BAR_IDLE; ++i)
        nanosleep(&(const struct timespec){.tv_nsec = 2000000L}, NULL);
    if (atomic_exchange(&bar->response, BAR_IDLE) == expected)
        return write(fd, report, size);
    return sent;
}

static void bar_read(struct bar_startup *bar, int fd,
                     unsigned char *report, int size)
{
    const int status = size >= 7 && report[0] == 0x20;
    // Inspect the receiver's actual status before any startup filtering.
    if (size >= 5 && report[0] == 0x22 && report[3] == 0x16) {
        atomic_store(&bar->response, BAR_IDLE);
    } else if (status) {
        int pending = atomic_load(&bar->response);
        // A concurrent timeout must not be rearmed by a late status.
        if (pending != BAR_IDLE)
            atomic_compare_exchange_strong(&bar->response, &pending,
                                           (report[3] & 2) ? BAR_ATTACHED : BAR_DETACHED);
    }
    uint64_t deadline = atomic_load(&bar->deadline);
    if (deadline <= 1)
        return;
    if (bar_now() < deadline) {
        if (status) {
            bar->deferred = (report[3] & 2) != 0;
            report[3] &= ~2u;
        }
        return;
    }
    // Ordinary Wii games may never request MotionPlus. Ask the remote for
    // its actual current status once, preserving rumble and avoiding stale
    // replayed buttons. If a status just arrived, it already does that job.
    if (atomic_compare_exchange_strong(&bar->deadline, &deadline, 1) &&
        bar->deferred && !status) {
        const unsigned char refresh[] = {0x15, atomic_load(&bar->rumble)};
        // Avoid touching the HIDAPI writer's error state on the reader thread.
        const ssize_t sent = write(fd, refresh, sizeof refresh);
        (void)sent;
    }
}
