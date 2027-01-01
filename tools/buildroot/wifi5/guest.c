// SPDX-License-Identifier: GPL-2.0-only
// Disposable QEMU PID 1. No physical radio, network namespace or block device.
#define _GNU_SOURCE
#include <fcntl.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <unistd.h>
#include <errno.h>

static const char *const modules[] = {
    "ath", "ath9k_hw", "ath9k_common", "ath9k_htc", "mt76", "mt76-usb",
    "mt76x02-lib", "mt76x02-usb", "mt76x0-common", "mt76x2-common",
    "mt76x0u", "mt76x2u"
};
#define COUNT (sizeof(modules)/sizeof(modules[0]))
#define REQUIRE(expr) do { if (!(expr)) { \
    printf("WIFI5_FAILED line=%d errno=%d\n", __LINE__, errno); \
    reboot(RB_AUTOBOOT); _exit(1); } } while (0)

static void module(const char *name, int insert)
{
    char path[128];
    if (insert) {
        snprintf(path, sizeof path, "/%s.ko", name);
        int fd = open(path, O_RDONLY);
        REQUIRE(fd >= 0);
        REQUIRE(!syscall(SYS_finit_module, fd, "", 0));
        close(fd);
    } else {
        snprintf(path, sizeof path, "%s", name);
        for (char *p=path; *p; p++) if (*p=='-') *p='_';
        REQUIRE(!syscall(SYS_delete_module, path, O_NONBLOCK));
    }
}

int main(void)
{
    struct utsname info;
    unsigned char note[8192];
    setbuf(stdout, NULL);
    REQUIRE(getpid() == 1);
    REQUIRE(!uname(&info));
    REQUIRE(!mount("sysfs", "/sys", "sysfs", 0, NULL));
    int fd = open("/sys/kernel/notes", O_RDONLY);
    REQUIRE(fd >= 0);
    ssize_t length = read(fd, note, sizeof note);
    close(fd);
    REQUIRE(length > 24);
    unsigned char *id = memmem(note, (size_t)length, "GNU\0", 4);
    REQUIRE(id && id + 24 <= note + length);
    printf("KERNEL %s\nBUILD_ID ", info.release);
    for (int i=4; i<24; i++) printf("%02x", id[i]);
    puts("");
    REQUIRE(!access("/sys/bus/usb/drivers/rt2800usb", F_OK));
    for (int cycle=1; cycle<=5; cycle++) {
        for (size_t i=0; i<COUNT; i++) module(modules[i], 1);
        REQUIRE(!access("/sys/bus/usb/drivers/mt76x2u", F_OK));
        REQUIRE(!access("/sys/bus/usb/drivers/mt76x0u", F_OK));
        REQUIRE(!access("/sys/bus/usb/drivers/ath9k_htc", F_OK));
        for (size_t i=COUNT; i; i--) module(modules[i-1], 0);
        REQUIRE(access("/sys/bus/usb/drivers/ath9k_htc",F_OK)<0 && errno==ENOENT);
        REQUIRE(access("/sys/bus/usb/drivers/mt76x2u",F_OK)<0 && errno==ENOENT);
        REQUIRE(access("/sys/bus/usb/drivers/mt76x0u",F_OK)<0 && errno==ENOENT);
        printf("CYCLE %d LOADED %zu UNLOADED %zu\n",cycle,COUNT,COUNT);
    }
    if (!access("/mac80211_hwsim.ko",F_OK)) {
        module("mac80211_hwsim", 1);
        REQUIRE(!access("/sys/class/net/wlan0/phy80211",F_OK));
        REQUIRE(!access("/sys/class/net/wlan1/phy80211",F_OK));
        puts("SIM_WLAN_PAIR_OK");
        module("mac80211_hwsim", 0);
    }
    puts("WIFI5_QEMU_OK");
    reboot(RB_AUTOBOOT);
    return 1;
}
