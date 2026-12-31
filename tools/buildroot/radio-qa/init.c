// SPDX-License-Identifier: MIT
// Test PID 1 for a network-isolated, diskless QEMU guest only.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <linux/if_tun.h>
#include <linux/tty.h>
#include <poll.h>
#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>
#include <sys/random.h>

#define HCIUARTSETPROTO _IOW('U', 200, int)
#define HCIUARTGETPROTO _IOR('U', 201, int)
#define HCIUARTGETDEVICE _IOR('U', 202, int)
#define HCIUARTSETFLAGS _IOW('U', 203, int)
#define CHECK(c) do { if (!(c)) { printf("ERROR %s line=%d errno=%d\n", \
    #c, __LINE__, errno); return 1; } } while (0)

static int wait_path(const char *path, int present)
{
    int tries = !strncmp(path, "/run/", 5) ? 400 : 60;
    for (int i = 0; i < tries; ++i) {
        if ((access(path, F_OK) == 0) == present) return 1;
        usleep(50000);
    }
    return 0;
}

static int identity(void)
{
    struct utsname u;
    CHECK(!uname(&u));
    printf("KERNEL %s %s\n", u.release, u.machine);
    CHECK(!strcmp(u.release, EXPECT_RELEASE));
    char note[4096], id[41] = {0};
    int fd = open("/sys/kernel/notes", O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    ssize_t n = read(fd, note, sizeof(note));
    close(fd);
    CHECK(n >= 24);
    char *gn = memmem(note, n, "GNU\0", 4);
    CHECK(gn && gn + 24 <= note + n);
    for (int i = 0; i < 20; ++i)
        snprintf(id + 2*i, 3, "%02x", (unsigned char)gn[4+i]);
    printf("BUILD_ID %s\n", id);
    CHECK(!strcmp(id, EXPECT_ID));
    return 0;
}

static int config(void)
{
    unsigned char a[4096], b[4096];
    int proc = open("/proc/config.gz", O_RDONLY | O_CLOEXEC);
    int expected = open("/config.gz", O_RDONLY | O_CLOEXEC);
    CHECK(proc >= 0 && expected >= 0);
    size_t total = 0;
    for (;;) {
        ssize_t n = read(proc, a, sizeof(a));
        CHECK(n >= 0 && read(expected, b, sizeof(b)) == n);
        if (!n) break;
        CHECK(!memcmp(a, b, n));
        total += n;
    }
    CHECK(total > 1024);
    printf("CONFIG_MATCH compressed=%zu\n", total);
    return 0;
}

static const char *modules[] = {
#include "modules.h"
};
#define MODULE_COUNT ((int)(sizeof(modules)/sizeof(modules[0])))

static int drivers(void)
{
    char path[128];
    int missing = 0;
    for (int i = 0; i < MODULE_COUNT; ++i) {
        snprintf(path, sizeof(path), "/%s.ko", modules[i]);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0 || syscall(SYS_finit_module, fd, "", 0)) {
            printf("MODULE_ERROR %s errno=%d\n", modules[i], errno);
            ++missing;
        } else printf("LOAD_OK %s\n", modules[i]);
        if (fd >= 0) close(fd);
    }
    CHECK(!missing);
    return 0;
}

static int unload(void)
{
    for (int i = MODULE_COUNT-1; i >= 0; --i) {
        char name[128];
        CHECK(strlen(modules[i]) < sizeof(name));
        strcpy(name, modules[i]);
        for (char *p = name; *p; ++p)
            if (*p == '-') *p = '_';
        CHECK(syscall(SYS_delete_module, name, O_NONBLOCK) == 0);
        printf("UNLOAD_OK %s\n", name);
    }
    return 0;
}

static int serial(void)
{
    char driver[512];
    CHECK(wait_path("/dev/ttyUSB0", 1));
    CHECK(realpath("/sys/class/tty/ttyUSB0/device/driver", driver) != NULL);
    CHECK(strstr(driver, "/ftdi_sio") != NULL);
    int fd = open("/dev/ttyUSB0", O_RDWR | O_CLOEXEC | O_NOCTTY);
    CHECK(fd >= 0);
    struct termios tty;
    CHECK(!tcgetattr(fd, &tty));
    cfmakeraw(&tty);
    CHECK(!cfsetspeed(&tty, B115200) && !tcsetattr(fd, TCSANOW, &tty));
    const char tx[] = "SA-USB-TX\n";
    const char rx[] = "SA-USB-RX\n";
    CHECK(write(fd, tx, sizeof(tx)-1) == sizeof(tx)-1);
    char buf[sizeof(rx)] = {0};
    size_t used = 0;
    while (used != sizeof(rx)-1) {
        struct pollfd event = {.fd = fd, .events = POLLIN};
        CHECK(poll(&event, 1, 3000) == 1 && (event.revents & POLLIN));
        ssize_t n = read(fd, buf + used, sizeof(rx)-1-used);
        CHECK(n > 0);
        used += n;
    }
    CHECK(!memcmp(buf, rx, sizeof(rx)-1));
    printf("USB_ROUNDTRIP ttyUSB0 %s 115200\n", driver);
    return 0;
}

static int hci(void)
{
    CHECK(!access("/sys/bus/usb/drivers/btusb", F_OK));
    int ctl = socket(AF_BLUETOOTH, SOCK_RAW | SOCK_CLOEXEC, 1 /* BTPROTO_HCI */);
    CHECK(ctl >= 0);
    puts("HCI_SOCKET_OK btusb");
    int master = posix_openpt(O_RDWR | O_CLOEXEC | O_NOCTTY);
    CHECK(master >= 0 && !grantpt(master) && !unlockpt(master));
    int slave = open(ptsname(master), O_RDWR | O_NOCTTY | O_CLOEXEC);
    CHECK(slave >= 0);
    int disc = N_HCI;
    CHECK(!ioctl(slave, TIOCSETD, &disc));
    CHECK(!ioctl(slave, HCIUARTSETFLAGS, 1UL /* HCI_UART_RAW_DEVICE */));
    CHECK(!ioctl(slave, HCIUARTSETPROTO, 0UL /* H4 */));
    CHECK(ioctl(slave, HCIUARTGETPROTO) == 0);
    int id = ioctl(slave, HCIUARTGETDEVICE);
    CHECK(id >= 0);
    char path[80];
    snprintf(path, sizeof(path), "/sys/class/bluetooth/hci%d", id);
    CHECK(wait_path(path, 1));
    printf("HCI_UART_H4_OK hci%d\n", id);
    // The PTY master acts as a synthetic controller. Verify both directions
    // through the H4 line discipline, not just creation of a sysfs entry.
    struct { sa_family_t family; unsigned short dev, channel; } peer =
        {AF_BLUETOOTH, (unsigned short)id, 1 /* HCI_CHANNEL_USER */};
    int bound = -1;
    for (int i = 0; i < 60; ++i) {
        bound = bind(ctl, (void *)&peer, sizeof(peer));
        if (!bound || errno != EBUSY) break;
        usleep(50000);
    }
    CHECK(!bound);
    const unsigned char request[] = {1, 0x01, 0x10, 0}; /* Read Local Version */
    const unsigned char reply[] = {4, 0x0e, 12, 1, 1, 0x10, 0, 9, 1, 0, 9, 0xff, 0xff, 1, 0};
    CHECK(write(ctl, request, sizeof(request)) == sizeof(request));
    unsigned char bytes[80];
    struct pollfd packet = {.fd = master, .events = POLLIN};
    CHECK(poll(&packet, 1, 2000) == 1);
    CHECK(read(master, bytes, sizeof(bytes)) == sizeof(request));
    CHECK(!memcmp(bytes, request, sizeof(request)));
    CHECK(write(master, reply, sizeof(reply)) == sizeof(reply));
    packet.fd = ctl;
    CHECK(poll(&packet, 1, 2000) == 1);
    CHECK(read(ctl, bytes, sizeof(bytes)) == sizeof(reply));
    CHECK(!memcmp(bytes, reply, sizeof(reply)));
    puts("HCI_UART_ROUNDTRIP_OK read-local-version");
    close(ctl);
    close(slave);
    close(master);
    CHECK(wait_path(path, 0));
    return 0;
}

static int up(int ctl, const char *name)
{
    struct ifreq req = {0};
    snprintf(req.ifr_name, sizeof(req.ifr_name), "%s", name);
    CHECK(!ioctl(ctl, SIOCGIFFLAGS, &req));
    req.ifr_flags |= IFF_UP;
    CHECK(!ioctl(ctl, SIOCSIFFLAGS, &req));
    return 0;
}

static int multicast(void)
{
    int ctl = socket(AF_INET, SOCK_DGRAM, 0);
    CHECK(ctl >= 0 && !up(ctl, "lo"));
    int tun = open("/dev/net/tun", O_RDWR | O_CLOEXEC);
    struct ifreq req = {.ifr_name = "wpan0", .ifr_flags = IFF_TUN | IFF_NO_PI};
    CHECK(tun >= 0 && !ioctl(tun, TUNSETIFF, &req) && !up(ctl, "wpan0"));
    int idx = if_nametoindex("wpan0");
    CHECK(idx > 0);
    printf("TUN_OK wpan0 ifindex=%d\n", idx);

    int fd = socket(AF_INET6, SOCK_DGRAM, 0);
    CHECK(fd >= 0);
    struct { struct in6_addr addr; uint32_t prefix; int index; } ll = { .prefix = 64, .index = idx };
    CHECK(inet_pton(AF_INET6, "fe80::135", &ll.addr) == 1);
    CHECK(!ioctl(fd, SIOCSIFADDR, &ll));
    struct sockaddr_in6 source = {.sin6_family = AF_INET6, .sin6_addr = ll.addr, .sin6_scope_id = idx};
    int rc = -1;
    for (int i = 0; i < 50 && rc < 0; ++i) {
        rc = bind(fd, (void *)&source, sizeof(source));
        if (rc < 0) usleep(50000);
    }
    CHECK(rc == 0);
    puts("LINK_LOCAL_OK fe80::135");
    struct sockaddr_in6 destination = {.sin6_family = AF_INET6, .sin6_port = htons(5353),
                                        .sin6_scope_id = idx};
    CHECK(inet_pton(AF_INET6, "ff02::fb", &destination.sin6_addr) == 1);
    struct ipv6_mreq group = {.ipv6mr_multiaddr = destination.sin6_addr, .ipv6mr_interface = idx};
    int rx = socket(AF_INET6, SOCK_DGRAM, 0);
    CHECK(rx >= 0);
    struct sockaddr_in6 any = {.sin6_family = AF_INET6, .sin6_port = htons(5353)};
    CHECK(!bind(rx, (void *)&any, sizeof(any)));
    CHECK(!setsockopt(rx, IPPROTO_IPV6, IPV6_JOIN_GROUP, &group, sizeof(group)));
    CHECK(!setsockopt(fd, IPPROTO_IPV6, IPV6_MULTICAST_IF, &idx, sizeof(idx)));
    // An isolated DNS-SD PTR question for _matter._tcp.local with QU clear.
    const unsigned char q[] = {0,0,0,0,0,1,0,0,0,0,0,0,7,'_','m','a','t','t','e','r',
                               4,'_','t','c','p',5,'l','o','c','a','l',0,0,12,0,1};
    CHECK(sendto(fd, q, sizeof(q), 0, (void *)&destination, sizeof(destination)) == sizeof(q));
    struct pollfd event = {.fd = rx, .events = POLLIN};
    CHECK(poll(&event, 1, 2000) == 1 && (event.revents & POLLIN));
    unsigned char buf[128];
    struct sockaddr_in6 sender;
    socklen_t size = sizeof(sender);
    CHECK(recvfrom(rx, buf, sizeof(buf), 0, (void *)&sender, &size) == sizeof(q));
    CHECK(!memcmp(buf, q, sizeof(q)) && !memcmp(&sender.sin6_addr, &ll.addr, sizeof(ll.addr)));
    CHECK(!setsockopt(rx, IPPROTO_IPV6, IPV6_LEAVE_GROUP, &group, sizeof(group)));
    puts("MDNS_IPV6_LOOP_OK ff02::fb:5353 _matter._tcp.local");
    struct ip_mreqn v4 = {.imr_ifindex = (int)if_nametoindex("lo")};
    CHECK(inet_pton(AF_INET, "224.0.0.251", &v4.imr_multiaddr) == 1);
    CHECK(!setsockopt(ctl, IPPROTO_IP, IP_ADD_MEMBERSHIP, &v4, sizeof(v4)));
    CHECK(!setsockopt(ctl, IPPROTO_IP, IP_DROP_MEMBERSHIP, &v4, sizeof(v4)));
    puts("MDNS_IPV4_MEMBERSHIP_OK 224.0.0.251");
    return 0;
}

// The stock daemon tests crypto availability before parsing --help. It waits
// indefinitely on error, so a successful exit and actual help text are required.
static pid_t start(char *const args[], const char *capture)
{
    pid_t pid = fork();
    if (pid == 0) {
        if (capture) {
            int fd = open(capture, O_CREAT | O_WRONLY | O_TRUNC, 0600);
            if (fd < 0 || dup2(fd, STDOUT_FILENO) < 0 || dup2(fd, STDERR_FILENO) < 0) _exit(126);
            close(fd);
        }
        execv(args[0], args);
        perror("exec");
        _exit(127);
    }
    return pid;
}

static int collect(pid_t pid, int ticks)
{
    if (pid < 1) return -1;
    int status;
    for (int i = 0; i < ticks; ++i) {
        int done = waitpid(pid, &status, WNOHANG);
        if (done < 0) return -1;
        if (done == pid) return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
        usleep(50000);
    }
    kill(pid, SIGKILL);
    waitpid(pid, &status, 0);
    return -1;
}

static int openthread(void)
{
    char *args[] = {"/thread-test", NULL};
    CHECK(!collect(start(args, NULL), 1800));
    return 0;
}

static int mesh_config(void)
{
    // cfgtest creates its own two synthetic applications, talks to the stock
    // daemon. Its raw output must stay in the guest RAM.
    char *args[] = {"/tools/mesh-cfgtest", NULL};
    int rc = collect(start(args, "/run/cfgtest"), 600);
    char result[32768];
    int fd = open("/run/cfgtest", O_RDONLY);
    CHECK(fd >= 0);
    ssize_t n = read(fd, result, sizeof(result)-1);
    close(fd);
    CHECK(!unlink("/run/cfgtest"));
    CHECK(n > 0 && n < (ssize_t)sizeof(result)-1);
    result[n] = 0;
    // The tester may print terminal colour sequences around its counters.
    char *next = result;
    for (const char *cursor = result; *cursor; ++cursor) {
        if (*cursor == 27 && cursor[1] == '[') {
            cursor += 2;
            while ((*cursor >= '0' && *cursor <= '9') || *cursor == ';') ++cursor;
            if (!*cursor) break;
            if (*cursor == 'm') continue;
        }
        *next++ = *cursor;
    }
    *next = 0;
    const char *tests[] = {
        "Config AppKey Add: Success",
        "Config Default TTL Set: Success",
        "Config Get Device Composition: Success",
        "Config Bind: Success",
        "Config Bind: Error Invalid Model"
    };
    const char *table = strstr(result, "Test Summary");
    CHECK(table);
    const char *summary = strstr(table, "Total: ");
    CHECK(summary);
    int total, passed, failed, skipped;
    CHECK(sscanf(summary, "Total: %d, Passed: %d (%*[0-9.]%%), Failed: %d, Not Run: %d",
                 &total, &passed, &failed, &skipped) == 4);
    printf("MESH_CFGTEST result_exit=%d total=%d passed=%d failed=%d not_run=%d\n",
           rc, total, passed, failed, skipped);
    // BlueZ 5.72 mesh-cfgtest.c sets EXIT_FAILURE on !l_tester_summarize(),
    // but ELL 0.64 returns the failure count. Verify the inverted exit *and*
    // all results explicitly. A killed or timed out child returns -1 here.
    CHECK(rc == EXIT_FAILURE && total == 5 && passed == 5 && failed == 0 && skipped == 0);
    for (unsigned i = 0; i < sizeof(tests)/sizeof(tests[0]); ++i) {
        const char *line = strstr(table, tests[i]);
        CHECK(line && line < summary);
        const char *end = strchr(line, '\n');
        const char *ok = strstr(line, "Passed");
        CHECK(end && ok && ok < end && end < summary);
    }
    puts("MESH_CFGTEST_OK");
    return 0;
}

static int mesh(void)
{
    unsigned char ready;
    CHECK(getrandom(&ready, 1, 0) == 1);
    char *help[] = {"/bluetooth-meshd", "--help", NULL};
    CHECK(!collect(start(help, NULL), 100));
    puts("MESH_HELP_OK");
    char *bus[] = {"/usr/bin/dbus-daemon", "--config-file=/dbus.conf", "--nofork", "--nopidfile", NULL};
    pid_t daemon = start(bus, NULL);
    CHECK(daemon > 0 && wait_path("/run/qa-bus", 1));
    CHECK(!setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/qa-bus", 1));
    char *ping[] = {"/usr/bin/dbus-send", "--session", "--type=method_call",
                    "--print-reply", "--reply-timeout=2000", "--dest=org.freedesktop.DBus",
                    "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames", NULL};
    CHECK(!collect(start(ping, "/run/names"), 60));
    puts("DBUS_SESSION_OK");
    char *run[] = {"/bluetooth-meshd", "--nodetach", "--io=unit:/run/io",
                   "--storage=/run/mesh", NULL};
    pid_t service = start(run, NULL);
    CHECK(service > 0 && wait_path("/run/io", 1));
    char *query[] = {"/usr/bin/dbus-send", "--session", "--type=method_call",
                     "--print-reply", "--reply-timeout=2000", "--dest=org.bluez.mesh",
                     "/org/bluez/mesh", "org.freedesktop.DBus.Introspectable.Introspect", NULL};
    for (int i = 0; i < 10; ++i) {
        if (!collect(start(query, "/run/schema"), 60)) {
            char reply[16384];
            int fd = open("/run/schema", O_RDONLY | O_CLOEXEC);
            CHECK(fd >= 0);
            ssize_t count = read(fd, reply, sizeof(reply)-1);
            close(fd);
            CHECK(count > 0);
            reply[count] = 0;
            if (strstr(reply, "org.bluez.mesh.Network1") && strstr(reply, "CreateNetwork")) {
                puts("MESH_DBUS_OK org.bluez.mesh.Network1 io=unit");
                CHECK(!kill(service, SIGTERM) && !collect(service, 100));
                if (!access("/tools/mesh-cfgtest", X_OK)) CHECK(!mesh_config());
                CHECK(!kill(daemon, SIGTERM) && !collect(daemon, 60));
                return 0;
            }
        }
        usleep(100000);
    }
    puts("MESH_DBUS_NOT_READY");
    return 1;
}

static int read_value(const char *path, char *out, size_t len)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    ssize_t count = read(fd, out, len-1);
    close(fd);
    CHECK(count > 0 && (size_t)count < len-1);
    out[count] = 0;
    out[strcspn(out, "\n")] = 0;
    return 0;
}

static int write_value(const char *path, const char *value, int verify)
{
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    ssize_t n = write(fd, value, strlen(value));
    close(fd);
    CHECK(n == (ssize_t)strlen(value));
    if (verify) {
        char actual[128];
        CHECK(!read_value(path, actual, sizeof(actual)));
        CHECK(!strcmp(actual, value));
        printf("CGROUP_READBACK %s=%s\n", path, actual);
    }
    return 0;
}

static int limits(void)
{
    const int radio2 = strstr(EXPECT_RELEASE, "-radio2") != NULL;
    char controllers[1024], files[128];
    CHECK(!mkdir("/cg", 0700));
    CHECK(!mount("none", "/cg", "cgroup2", MS_NODEV | MS_NOSUID | MS_NOEXEC, NULL));
    CHECK(!read_value("/cg/cgroup.controllers", controllers, sizeof(controllers)));
    printf("CGROUP_CONTROLLERS %s\n", controllers);
    CHECK(strstr(controllers, "cpu") && strstr(controllers, "pids"));
    CHECK((strstr(controllers, "memory") != NULL) == radio2);
    CHECK(!write_value("/cg/cgroup.subtree_control",
                       radio2 ? "+cpu +pids +memory" : "+cpu +pids", 0));
    CHECK(!mkdir("/cg/qa", 0700));
    CHECK(!write_value("/cg/qa/pids.max", "16", 1));
    if (radio2) {
        CHECK(!write_value("/cg/qa/memory.max", "33554432", 1));
        CHECK(!write_value("/cg/qa/cpu.max", "50000 100000", 1));
        CHECK(!read_value("/cg/qa/memory.current", files, sizeof(files)));
        puts("CGROUP2_LIMITS_OK");
    } else {
        CHECK(access("/cg/qa/memory.max", F_OK) < 0 && errno == ENOENT);
        CHECK(access("/cg/qa/cpu.max", F_OK) < 0 && errno == ENOENT);
        puts("CGROUP2_NO_LIMITS_CONTROL");
    }
    CHECK(!rmdir("/cg/qa"));
    CHECK(!umount("/cg"));
    return 0;
}

static int test(const char *name, int (*fn)(void))
{
    int result;
    printf("START %s\n", name);
    pid_t child = fork();
    if (child == 0) _exit(fn());
    CHECK(child > 0 && waitpid(child, &result, 0) == child);
    if (!WIFEXITED(result) || WEXITSTATUS(result)) {
        printf("FAIL %s status=%d\n", name, result);
        return 1;
    }
    printf("PASS %s\n", name);
    return 0;
}

int main(void)
{
    if (getpid() != 1 || mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) ||
        mount("proc", "/proc", "proc", MS_RDONLY, NULL) ||
        mount("sysfs", "/sys", "sysfs", MS_RDONLY, NULL))
        return 1;
    mkdir("/dev/pts", 0755);
    if (mount("devpts", "/dev/pts", "devpts", 0, "ptmxmode=0666")) return 1;
    int console = open("/dev/console", O_RDWR);
    if (console < 0) return 1;
    for (int i = 0; i < 3; ++i)
        if (dup2(console, i) < 0) return 1;
    setbuf(stdout, NULL);
    setbuf(stderr, NULL);
    int no_usb = getenv("SA_QA_SKIP_SERIAL") && !strcmp(getenv("SA_QA_SKIP_SERIAL"), "1");
    int errors = test("identity", identity);
    if (!errors) {
        errors += test("ikconfig", config);
        if (strstr(EXPECT_RELEASE, "-radio")) errors += test("limits", limits);
        errors += test("usb-drivers", drivers);
        if (no_usb) puts("SKIP usb-serial reason=no-emulated-usb-bus");
        else errors += test("usb-serial", serial);
        errors += test("hci", hci);
        errors += test("ip", multicast);
        if (!access("/thread-test", X_OK)) errors += test("openthread", openthread);
        errors += test("mesh", mesh);
        errors += test("unload", unload);
    }
    puts(errors ? "RADIO_QEMU_FAILED" :
         no_usb ? "RADIO_QEMU_NO_USB_BUS_OK" : "RADIO_QEMU_OK");
    reboot(RB_AUTOBOOT);
    return 1;
}
