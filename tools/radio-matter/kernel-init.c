// SPDX-License-Identifier: MIT
// Test-only PID 1 for diskless QEMU. A local TAP never connects to a host network.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/if_tun.h>
#include <net/if.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>
#include <time.h>

#define CHECK(c) do { if (!(c)) { printf("FAIL line %d errno %d\n", __LINE__, errno); return 1; } } while (0)

static int up(int ctl, const char *name)
{
    struct ifreq r = {0};
    snprintf(r.ifr_name, sizeof r.ifr_name, "%s", name);
    CHECK(!ioctl(ctl, SIOCGIFFLAGS, &r));
    r.ifr_flags |= IFF_UP;
    return ioctl(ctl, SIOCSIFFLAGS, &r);
}

static int start(void)
{
    struct utsname u;
    CHECK(!uname(&u));
    printf("Linux %s %s\n", u.release, u.machine);
    // bpim2u has no usable RTC in this fixture. Use actual host UTC at boot.
    char cmdline[1024] = {0};
    int boot = open("/proc/cmdline", O_RDONLY | O_CLOEXEC);
    CHECK(boot >= 0 && read(boot, cmdline, sizeof cmdline - 1) > 0);
    close(boot);
    char *stamp = strstr(cmdline, "sa_lab_epoch=");
    CHECK(stamp);
    struct timespec utc = { .tv_sec = strtoll(stamp + 13, NULL, 10) };
    CHECK(utc.tv_sec > 1704067200 && !clock_settime(CLOCK_REALTIME, &utc));
    printf("UTC from test host: %lld\n", (long long)utc.tv_sec);
    char memory[256] = {0};
    int proc = open("/proc/meminfo", O_RDONLY | O_CLOEXEC);
    CHECK(proc >= 0 && read(proc, memory, sizeof memory - 1) > 0);
    close(proc);
    memory[strcspn(memory, "\n")] = 0;
    puts(memory);
    const char *files[] = {"/ipv6.ko", "/tun.ko"};
    for (size_t i=0; i<2; i++) {
        int fd = open(files[i], O_RDONLY | O_CLOEXEC);
        if (fd < 0 && errno == ENOENT) continue;
        CHECK(fd >= 0 && !syscall(SYS_finit_module, fd, "", 0));
        close(fd);
    }
    int ctl = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    CHECK(ctl >= 0 && !up(ctl,"lo"));
    int tap = open("/dev/net/tun", O_RDWR | O_CLOEXEC);
    struct ifreq r = {.ifr_name = "fixture0", .ifr_flags = IFF_TAP|IFF_NO_PI};
    CHECK(tap >= 0 && !ioctl(tap,TUNSETIFF,&r));
    struct sockaddr_in ip4 = {.sin_family=AF_INET};
    CHECK(inet_pton(AF_INET, "192.0.2.1", &ip4.sin_addr) == 1);
    memcpy(&r.ifr_addr, &ip4, sizeof ip4);
    CHECK(!ioctl(ctl,SIOCSIFADDR,&r));
    CHECK(!up(ctl, "fixture0"));
    unsigned index = if_nametoindex("fixture0");
    int fd = socket(AF_INET6, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    CHECK(index > 0 && fd >= 0);
    struct { struct in6_addr addr; uint32_t prefix; unsigned index; } ll = { .prefix = 64, .index = index };
    CHECK(inet_pton(AF_INET6, "fd31:2019:4::1", &ll.addr)==1);
    CHECK(!ioctl(fd,SIOCSIFADDR,&ll));
    CHECK(!setsockopt(fd,IPPROTO_IPV6,IPV6_MULTICAST_IF,&index,sizeof index));
    CHECK(!setsockopt(ctl,IPPROTO_IP,IP_MULTICAST_IF,&ip4.sin_addr,sizeof ip4.sin_addr));
    puts("IPv4, IPv6 multicast interface PASS");
    sleep(3);
    int fixture = strstr(cmdline, "sa_lab_fixture=1") != NULL;
    if (fixture) {
        pid_t lamp = fork();
        CHECK(lamp >= 0);
        if (lamp == 0) {
            if (chdir("/lab")) _exit(127);
            int null = open("/dev/null", O_WRONLY);
            if (null < 0 || dup2(null,1)<0 || dup2(null,2)<0) _exit(126);
            setenv("HOME", "/lab", 1);
            setenv("MATTER_QEMU_FIXTURE", "1", 1);
            execl("/lab/node", "node", "--max-old-space-size=144", "/lab/fixture.mjs", (char *)NULL);
            _exit(125);
        }
    }
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        setenv("HOME", "/lab", 1);
        setenv("NODE_NO_WARNINGS", "1", 1);
        if (chdir("/lab")) _exit(125);
        if (fixture) setenv("MATTER_QEMU_FIXTURE", "1", 1);
        execl("/lab/node", "node", "--max-old-space-size=144", "/lab/kernel-probe.mjs",
              "--listen-address", "/run/sa02m-matter.sock", "--storage-path", "/lab/data",
              "--primary-interface", "fixture0", "--dcl-offline", "--disable-ota",
              "--disable-dashboard", "--log-level", "critical",
              fixture ? "--enable-test-net-dcl" : (char *)NULL, (char *)NULL);
        printf("Node exec errno %d\n", errno);
        _exit(126);
    }
    int status = 0;
    CHECK(waitpid(pid, &status, 0) == pid);
    printf("Node exit status %d\n", status);
    return !WIFEXITED(status) || WEXITSTATUS(status) != 0;
}

int main(void)
{
    if (getpid()!=1 || mount("devtmpfs","/dev","devtmpfs",0,NULL) ||
        mount("proc","/proc","proc",MS_RDONLY,NULL) ||
        mount("sysfs","/sys","sysfs",MS_RDONLY,NULL)) return 1;
    int console = open("/dev/console", O_RDWR);
    if (console < 0) return 1;
    dup2(console,0); dup2(console,1); dup2(console,2);
    setbuf(stdout,NULL);
    puts(start() ? "MATTER_QEMU_FAILED" : "MATTER_QEMU_OK");
    reboot(RB_AUTOBOOT);
    return 1;
}
