// SPDX-License-Identifier: MIT
// Integration fixture: two upstream OpenThread simulated RCPs, no host sockets.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/random.h>
#include <sys/wait.h>
#include <unistd.h>

#define OT_VERSION "OPENTHREAD/48b630210ceb"
#define ASSERT(c) do { if (!(c)) { printf("THREAD_ERROR line=%d errno=%d\n", \
    __LINE__, errno); return 1; } } while (0)
static pid_t launch(char *const argv[], int capture)
{
    pid_t child = fork();
    if (!child) {
        if (capture) {
            int fd = open("/run/reply", O_WRONLY | O_CREAT | O_TRUNC, 0600);
            if (fd < 0 || dup2(fd, STDOUT_FILENO) < 0) _exit(126);
            close(fd);
            int error = open("/dev/null", O_WRONLY);
            if (error < 0 || dup2(error, STDERR_FILENO) < 0) _exit(126);
            close(error);
        }
        execv(argv[0], argv);
        perror("exec");
        _exit(127);
    }
    return child;
}

static int collect(pid_t pid, int ticks, int term)
{
    if (pid < 1) return 1;
    for (int i = 0; i < ticks; ++i) {
        int status = -1;
        int ret = waitpid(pid, &status, WNOHANG);
        if (ret < 0) return 1;
        if (ret == pid) {
            if (term && WIFSIGNALED(status) && WTERMSIG(status) == SIGTERM) return 0;
            return !WIFEXITED(status) || WEXITSTATUS(status);
        }
        usleep(50000);
    }
    kill(pid, SIGKILL);
    waitpid(pid, NULL, 0);
    return 1;
}

static pid_t radio(int index)
{
    char *dev = index ? "wpan1" : "wpan0";
    char *path = index ? "/run/ot1" : "/run/ot0";
    char *sock = index ? "/run/openthread-wpan1.sock" : "/run/openthread-wpan0.sock";
    char *url = index ? "spinel+hdlc+forkpty:///ot-rcp?forkpty-arg=2"
                      : "spinel+hdlc+forkpty:///ot-rcp?forkpty-arg=1";
    if (mkdir(path, 0700)) return -1;
    char *argv[] = {"/ot-daemon", "-I", dev, "-B", "lo", "-v", "-d", "2",
                    "--data-path", path, url, NULL};
    pid_t child = launch(argv, 0);
    if (child < 1) return -1;
    for (int i = 0; i < 240; ++i) {
        int status;
        if (waitpid(child, &status, WNOHANG) == child) {
            printf("THREAD_EXIT %s status=%d\n", dev, status);
            return -1;
        }
        if (if_nametoindex(dev) && !access(sock, F_OK)) return child;
        usleep(50000);
    }
    return -1;
}

// Test CLI parser compatibility using the exact bytes (including CRLF).
// Only fixed commands with no private parameters may be captured.
static int trace(int index, const char *cmd, const char *a, const char *b, const char *data)
{
    if (!getenv("SA_QA_TRACE_CLI")) return 0;
    if (!strcmp(cmd, "dataset") && a && !strcmp(a, "active") && b && !strcmp(b, "-ns")) {
        const char *key = strstr(data, "Network Key:");
        const char *pskc = strstr(data, "PSKc:");
        ASSERT(key && pskc);
        ASSERT(strcspn(key, "\r\n") == strlen("Network Key: [Redacted]"));
        ASSERT(strcspn(pskc, "\r\n") == strlen("PSKc: [Redacted]"));
        ASSERT(!strncmp(key, "Network Key: [Redacted]", strlen("Network Key: [Redacted]")));
        ASSERT(!strncmp(pskc, "PSKc: [Redacted]", strlen("PSKc: [Redacted]")));
        ASSERT(!strstr(key+1, "Network Key:") && !strstr(pskc+1, "PSKc:"));
    } else if (!((!a && (!strcmp(cmd, "version") || !strcmp(cmd, "state") || !strcmp(cmd, "ifconfig") ||
                       !strcmp(cmd, "networkname") || !strcmp(cmd, "channel") || !strcmp(cmd, "discover"))) ||
                 (!strcmp(cmd, "rcp") && a && !strcmp(a, "version") && !b) ||
                 (!strcmp(cmd, "neighbor") && a && !strcmp(a, "table") && !b))) {
        return 0;
    }
    printf("THREAD_TRACE wpan%d %s%s%s%s%s hex=", index, cmd, a ? " " : "", a ? a : "",
           b ? " " : "", b ? b : "");
    for (const unsigned char *p = (const unsigned char *)data; *p; ++p) printf("%02x", *p);
    puts("");
    return 0;
}

static int query(int index, char *cmd, char *a, char *b, char *c, char data[4096])
{
    char *args[] = {"/ot-ctl", "-I", index ? "wpan1" : "wpan0", cmd, a, b, c, NULL};
    if (collect(launch(args, 1), 320, 0)) return -1;
    int fd = open("/run/reply", O_RDONLY);
    if (fd < 0) return -1;
    ssize_t n = read(fd, data, 4095);
    close(fd);
    if (unlink("/run/reply") || n <= 0 || n == 4095) return -1;
    data[n] = 0;
    if (!strstr(data, "Done") || strstr(data, "Error ")) {
        printf("THREAD_CLI_REFUSED wpan%d %s\n", index, cmd);
        return -1;
    }
    return c ? 0 : trace(index, cmd, a, b, data);
}

static int ctl(int index, const char *needle, char *cmd, char *a, char *b)
{
    char data[4096];
    if (query(index, cmd, a, b, NULL, data)) return -1;
    return !needle || strstr(data, needle);
}

static int versions(int index)
{
    ASSERT(ctl(index, OT_VERSION "; POSIX;", "version", NULL, NULL) == 1);
    ASSERT(ctl(index, OT_VERSION "; SIMULATION;", "rcp", "version", NULL) == 1);
    printf("THREAD_VERSIONS_OK wpan%d %s POSIX SIMULATION\n", index, OT_VERSION);
    return 0;
}

static int join_and_ping(void)
{
    // A test-only network generated by this guest. The complete dataset and
    // CLI output never leave the VM's RAM. Do not print them, even on failure.
    char dataset[4096], response[4096], address[4096];
    ASSERT(!query(0, "dataset", "active", "-x", NULL, dataset));
    char *tlvs = dataset + strspn(dataset, "> \t\n\r");
    size_t n = strspn(tlvs, "0123456789abcdefABCDEF");
    ASSERT(n >= 32 && n <= 508 && n % 2 == 0 && (tlvs[n] == '\n' || tlvs[n] == '\r'));
    tlvs[n] = 0;
    int status = query(1, "dataset", "set", "active", tlvs, response);
    explicit_bzero(dataset, sizeof(dataset));
    explicit_bzero(response, sizeof(response));
    ASSERT(!status);
    ASSERT(ctl(1, NULL, "thread", "start", NULL) == 1);
    int attached = 0;
    for (int i = 0; i < 24 && !attached; ++i) {
        sleep(1);
        ASSERT(!query(1, "state", NULL, NULL, NULL, response));
        attached = strstr(response, "child") != NULL || strstr(response, "router") != NULL;
    }
    ASSERT(attached);
    ASSERT(ctl(0, "leader", "state", NULL, NULL) == 1);
    puts("THREAD_ATTACHED_OK wpan1 to wpan0");
    for (int i = 0; i < 2; ++i) {
        ASSERT(ctl(i, "up", "ifconfig", NULL, NULL) == 1);
        ASSERT(ctl(i, "SA-QA", "dataset", "active", "-ns") == 1);
        ASSERT(ctl(i, NULL, "neighbor", "table", NULL) == 1);
    }
    // Both Linux wpan devices are in the same network namespace. Link-local
    // scope makes the reply path unambiguous without changing routing policy.
    for (int from = 1; from >= 0; --from) {
        ASSERT(!query(1-from, "ipaddr", "linklocal", NULL, NULL, address));
        char *peer = address + strspn(address, "> \t\n\r");
        peer[strcspn(peer, " \t\n\r")] = 0;
        struct in6_addr addr;
        ASSERT(inet_pton(AF_INET6, peer, &addr) == 1 && IN6_IS_ADDR_LINKLOCAL(&addr));
        int received = 0;
        for (int i = 0; i < 3 && !received; ++i) {
            ASSERT(!query(from, "ping", peer, NULL, NULL, response));
            received = strstr(response, "1 packets transmitted, 1 packets received.") &&
                       strstr(response, "bytes from ") && strstr(response, peer) &&
                       strstr(response, "icmp_seq=");
        }
        ASSERT(received);
        printf("THREAD_ICMPV6_OK wpan%d to wpan%d link-local\n", from, 1-from);
    }
    ASSERT(ctl(1, NULL, "thread", "stop", NULL) == 1);
    ASSERT(ctl(1, "disabled", "state", NULL, NULL) == 1);
    return 0;
}

int main(void)
{
    setbuf(stdout, NULL);
    ASSERT(getppid() > 0);
    // Do not let the simulator or daemon start before kernel RNG readiness.
    unsigned char ready;
    ASSERT(getrandom(&ready, 1, 0) == 1);
    puts("THREAD_RNG_READY");
    pid_t first = radio(0);
    ASSERT(first > 0);
    ASSERT(ctl(0, "disabled", "state", NULL, NULL) == 1);
    ASSERT(ctl(0, "down", "ifconfig", NULL, NULL) == 1);
    ASSERT(ctl(0, NULL, "neighbor", "table", NULL) == 1);
    ASSERT(!versions(0));
    puts("THREAD_SPINEL_READY wpan0");
    ASSERT(ctl(0, NULL, "dataset", "init", "new") == 1);
    ASSERT(ctl(0, NULL, "dataset", "channel", "15") == 1);
    ASSERT(ctl(0, NULL, "dataset", "networkname", "SA-QA") == 1);
    ASSERT(ctl(0, NULL, "dataset", "commit", "active") == 1);
    ASSERT(ctl(0, NULL, "ifconfig", "up", NULL) == 1);
    ASSERT(ctl(0, NULL, "thread", "start", NULL) == 1);
    int leader = 0;
    for (int i = 0; i < 16 && !leader; ++i) {
        sleep(1);
        int match = ctl(0, "leader", "state", NULL, NULL);
        ASSERT(match >= 0);
        leader = match;
    }
    ASSERT(leader);
    ASSERT(ctl(0, "15", "channel", NULL, NULL) == 1);
    ASSERT(ctl(0, "SA-QA", "networkname", NULL, NULL) == 1);
    puts("THREAD_LEADER_OK wpan0 channel=15");
    pid_t second = radio(1);
    ASSERT(second > 0);
    ASSERT(ctl(1, "disabled", "state", NULL, NULL) == 1);
    ASSERT(!versions(1));
    ASSERT(ctl(1, NULL, "ifconfig", "up", NULL) == 1);
    ASSERT(ctl(1, "up", "ifconfig", NULL, NULL) == 1);
    int discovered = 0;
    for (int i = 0; i < 4 && !discovered; ++i) {
        discovered = ctl(1, "SA-QA", "discover", NULL, NULL);
        ASSERT(discovered >= 0);
    }
    ASSERT(discovered == 1);
    puts("THREAD_DISCOVERY_OK wpan1 received SA-QA on channel 15");
    ASSERT(!join_and_ping());
    ASSERT(ctl(1, NULL, "ifconfig", "down", NULL) == 1);
    ASSERT(!kill(second, SIGTERM));
    ASSERT(!collect(second, 120, 1));
    ASSERT(ctl(0, NULL, "thread", "stop", NULL) == 1);
    ASSERT(ctl(0, "disabled", "state", NULL, NULL) == 1);
    ASSERT(ctl(0, NULL, "ifconfig", "down", NULL) == 1);
    ASSERT(!kill(first, SIGTERM));
    ASSERT(!collect(first, 120, 1));
    ASSERT(!if_nametoindex("wpan0") && !if_nametoindex("wpan1"));
    puts("THREAD_PAIR_STOPPED");
    return 0;
}
