// Exercise the packaged startup logic without a HID library, devices or sleeps.
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <wchar.h>

enum { HID_API_BUS_USB = 1 };
struct hid_device_info {
    int bus_type, vendor_id, product_id;
    const wchar_t *product_string;
};
typedef struct {
    struct hid_device_info info;
    int writes, rumble;
} hid_device;
static const hid_device bar = {{HID_API_BUS_USB, 0x057e, 0x0306, L"Mayflash Wiimote PC Adapter"}, 0, 0};
static int now_ms, delays;
static hid_device *reader;

// Feed the read side of the same handle while the writer waits for a reply.
enum reply { BYPASS, SILENT, QUICK_ACK, TRANSITION, REVERSED, OPPOSITE, LATE_ACK, ERROR_ACK, SHORT_STATUS };
static struct exchange {
    struct bar_startup *state;
    enum reply reply;
    unsigned char expected[23];
    size_t size;
    ssize_t result;
    int writes, elapsed;
} tx;
static void deliver_reply(void);

static int fake_clock(clockid_t clock, struct timespec *ts)
{
    assert(clock == CLOCK_MONOTONIC);
    ts->tv_sec = now_ms / 1000;
    ts->tv_nsec = (now_ms % 1000) * 1000000L;
    return 0;
}

static const struct hid_device_info *hid_get_device_info(hid_device *device)
{
    return &device->info;
}

static ssize_t fake_write(int fd, const void *buf, size_t size)
{
    const unsigned char *data = buf;
    assert(fd == 42);
    if (tx.state) {
        assert(size == tx.size && !memcmp(data, tx.expected, size));
        ++tx.writes;
        assert(tx.writes <= 2);
        if (tx.writes == 2)
            assert(tx.elapsed == 120);
        return tx.result;
    }
    assert(reader);
    assert(size == 2 && data[0] == 0x15);
    reader->writes++;
    reader->rumble = data[1];
    return 2;
}

static int fake_sleep(const struct timespec *delay, struct timespec *left)
{
    assert(delay->tv_sec == 0 && !left);
    if (tx.state) {
        assert(delay->tv_nsec == 2000000L && tx.writes == 1);
        now_ms += 2;
        tx.elapsed += 2;
        assert(tx.elapsed <= 120);
        deliver_reply();
        return 0;
    }
    assert(delay->tv_nsec == 30000000L);
    delays++;
    return 0;
}

#define nanosleep fake_sleep
#define write fake_write
#define clock_gettime fake_clock
#include "../integration/dolphinbar/startup.h"

static const unsigned char init[] = {0x16, 4, 0xa4, 0, 0xf0, 1, 0x55};

static void deliver_reply(void)
{
    // Initialization reports a detach. Nunchuk activation reports an attach.
    unsigned char expected = tx.expected[4] == 0xfe ? 0x1e : 0x1c;
    unsigned char status[] = {0x20, 0, 8, expected, 0, 0, 90};
    unsigned char ack[] = {0x22, 0, 8, 0x16, 0};
    if (tx.elapsed == 2 && tx.reply == QUICK_ACK)
        bar_read(tx.state, 42, ack, sizeof ack);
    if (tx.elapsed == 4 && tx.reply != SILENT) {
        if (tx.reply == OPPOSITE)
            status[3] ^= 2;
        bar_read(tx.state, 42, status, tx.reply == SHORT_STATUS ? 6 : 7);
        assert(status[2] == 8 && status[3] == (tx.reply == OPPOSITE ? expected ^ 2 : expected));
    }
    if (tx.elapsed == 24 && tx.reply == REVERSED) {
        status[3] ^= 2;
        bar_read(tx.state, 42, status, sizeof status);
        assert(status[3] == (expected ^ 2));
    }
    if (tx.elapsed == 120 && (tx.reply == LATE_ACK || tx.reply == ERROR_ACK)) {
        ack[4] = tx.reply == ERROR_ACK ? 7 : 0;
        bar_read(tx.state, 42, ack, sizeof ack);
    }
    if (tx.elapsed == 20 && tx.reply == TRANSITION) {
        ack[3] = 0x12; // Report mode ACK cannot confirm a memory write.
        bar_read(tx.state, 42, ack, sizeof ack);
    }
}

static void transfer(struct bar_startup *state, const unsigned char *data, size_t size,
                     ssize_t result, enum reply reply)
{
    tx = (struct exchange){.state = state, .size = size, .result = result, .reply = reply};
    assert(size <= sizeof tx.expected);
    memcpy(tx.expected, data, size);
    assert(bar_send(state, reader, 42, data, size) == result);
    assert(tx.writes == (reply == TRANSITION ? 2 : 1));
    if (reply == BYPASS)
        assert(!tx.elapsed);
    if (reply == QUICK_ACK)
        assert(tx.elapsed == 2);
    if (reply == SILENT)
        assert(tx.elapsed == 120);
    tx.state = NULL;
}

static void check_command(struct bar_startup *state, const unsigned char command[7])
{
    unsigned char padded[23] = {0};
    memcpy(padded, command, 7);
    padded[1] |= 1; // Rumble bit.
    padded[21] = 0x5a;
    transfer(state, padded, 22, 22, TRANSITION);
    transfer(state, padded, 23, 23, BYPASS);
    transfer(state, command, 7, 7, SILENT);
    transfer(state, command, 7, 7, REVERSED);
    transfer(state, command, 7, 7, OPPOSITE);
    transfer(state, command, 7, 7, LATE_ACK);
    transfer(state, command, 7, 7, ERROR_ACK);
    transfer(state, command, 7, 7, SHORT_STATUS);
    transfer(state, command, 7, 7, QUICK_ACK);
    transfer(state, command, 7, 6, BYPASS);
    transfer(state, command, 7, -1, BYPASS);
    transfer(state, command, 6, 6, BYPASS);
    for (size_t i = 0; i < 7; i++) {
        unsigned char different[7];
        memcpy(different, command, sizeof different);
        different[i] ^= 2;
        transfer(state, different, sizeof different, sizeof different, BYPASS);
    }
}

static void motionplus_retry(hid_device device, int supported)
{
    const unsigned char start[] = {0x16, 4, 0xa6, 0, 0xf0, 1, 0x55};
    const unsigned char activate[] = {0x16, 4, 0xa6, 0, 0xfe, 1, 5};
    struct bar_startup state;
    bar_init(&state);
    now_ms = 100;
    reader = &device;
    transfer(&state, start, 7, 7, BYPASS);
    transfer(&state, activate, 7, 7, BYPASS);
    transfer(&state, init, 7, 7, BYPASS);
    if (!supported) {
        transfer(&state, start, 7, 7, BYPASS);
        transfer(&state, activate, 7, 7, BYPASS);
        return;
    }
    transfer(&state, start, 7, 7, QUICK_ACK);
    transfer(&state, activate, 7, 7, TRANSITION);
    // The failing Zelda transition occurred after the initial startup window.
    now_ms += 8300;
    transfer(&state, start, 7, 7, TRANSITION);
    transfer(&state, activate, 7, 7, TRANSITION);
    check_command(&state, start);
    check_command(&state, activate);
}

static void status(struct bar_startup *state, hid_device *device, int deferred)
{
    unsigned char report[] = {0x20, 0x12, 0xa5, 0xff, 0, 0, 0x64};
    unsigned char expected[] = {0x20, 0x12, 0xa5, deferred ? 0xfd : 0xff, 0, 0, 0x64};
    reader = device;
    bar_read(state, 42, report, sizeof report);
    assert(!memcmp(report, expected, sizeof report));
}

static void motion(struct bar_startup *state, hid_device *device)
{
    unsigned char report[22], expected[22];
    for (size_t i = 0; i < sizeof report; i++)
        report[i] = 0x37 + i; // Buttons, accelerometer, IR and extension data.
    memcpy(expected, report, sizeof report);
    reader = device;
    bar_read(state, 42, report, sizeof report);
    assert(!memcmp(report, expected, sizeof report));
}

static void startup(int rumble, int activate, int fresh_status)
{
    struct bar_startup state;
    hid_device device = bar;
    now_ms = 1234;
    bar_init(&state);
    status(&state, &device, 0);
    bar_write(&state, &device, init, sizeof init);
    status(&state, &device, 1);
    motion(&state, &device);
    const unsigned char leds[] = {0x11, 0xf0 | rumble};
    bar_write(&state, &device, leds, sizeof leds);
    if (activate) {
        const unsigned char plus[] = {0x16, 4 | rumble, 0xa6, 0, 0xfe, 1, 5};
        bar_write(&state, &device, plus, sizeof plus);
    }
    now_ms += 2999;
    status(&state, &device, !activate);
    assert(!device.writes);
    now_ms++;
    if (fresh_status)
        status(&state, &device, 0);
    motion(&state, &device);
    int refresh = !activate && !fresh_status;
    assert(device.writes == refresh && (!refresh || device.rumble == rumble));
    bar_write(&state, &device, init, sizeof init);
    status(&state, &device, 0);
    now_ms += 3001;
    motion(&state, &device);
    assert(device.writes == refresh);
}

static void pacing(hid_device device, int supported, int activate)
{
    const unsigned char fb[] = {0x16, 5, 0xa4, 0, 0xfb, 1, 0};
    const unsigned char read_id[] = {0x17, 4, 0xa4, 0, 0xfa, 0, 6};
    const unsigned char plus[] = {0x16, 4, 0xa6, 0, 0xfe, 1, 5};
    const unsigned char led[] = {0x11, 0x10};
    struct bar_startup state;
    bar_init(&state);
    now_ms = 100;
    delays = 0;
    bar_pace(&state, fb, sizeof fb);
    bar_write(&state, &device, init, sizeof init);
    bar_pace(&state, init, sizeof init);
    bar_pace(&state, fb, sizeof fb - 1);
    bar_pace(&state, led, sizeof led);
    bar_pace(&state, plus, sizeof plus);
    assert(!delays);
    bar_pace(&state, fb, sizeof fb);
    if (activate)
        bar_write(&state, &device, plus, sizeof plus);
    now_ms += 3001;
    motion(&state, &device);
    bar_pace(&state, read_id, sizeof read_id);
    assert(delays == (supported ? 2 - activate : 0));
    now_ms += 1999;
    bar_pace(&state, read_id, sizeof read_id);
    bar_write(&state, &device, init, sizeof init);
    bar_pace(&state, fb, sizeof fb);
    assert(delays == (supported ? 2 - activate : 0));
}

int main(void)
{
    motionplus_retry(bar, 1);
    pacing(bar, 1, 0);
    pacing(bar, 1, 1);
    for (int rumble = 0; rumble <= 1; rumble++) {
        startup(rumble, 0, 0);
        startup(rumble, 0, 1);
        startup(rumble, 1, 0);
    }
    hid_device other[] = {bar, bar, bar, bar, bar};
    other[0].info.bus_type = 2;
    other[1].info.vendor_id++;
    other[2].info.product_id++;
    other[3].info.product_string = L"Nintendo RVL-CNT-01";
    other[4].info.product_string = NULL;
    for (size_t i = 0; i < sizeof other / sizeof *other; i++) {
        motionplus_retry(other[i], 0);
        pacing(other[i], 0, 0);
        struct bar_startup state;
        bar_init(&state);
        bar_write(&state, &other[i], init, sizeof init);
        status(&state, &other[i], 0);
        now_ms += 3001;
        motion(&state, &other[i]);
        assert(!other[i].writes);
    }
    return 0;
}
