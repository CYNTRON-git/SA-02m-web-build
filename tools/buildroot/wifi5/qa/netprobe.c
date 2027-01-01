// SPDX-License-Identifier: GPL-2.0-only
/* Fixed, private endpoints of the disconnected HWSIM guest. */
#include <arpa/inet.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define MUST(x) do { if (!(x)) { perror(#x); exit(1); } } while (0)
#define WAN "192.0.2.44"
#define LAN0 "192.168.56.2"
#define LAN "192.168.57.2"
#define UPLINK "10.91.2.2"
#define AP "10.91.2.4"
#define BLOCK 8192
#define BURST 32

static struct sockaddr_in address(const char *ip, unsigned port){
    struct sockaddr_in a={.sin_family=AF_INET,.sin_port=htons(port)};
    MUST(inet_pton(AF_INET,ip,&a.sin_addr)==1);
    return a;
}

static int opened(int udp){
    int fd=socket(AF_INET,udp ? SOCK_DGRAM : SOCK_STREAM,0);
    MUST(fd>=0);
    struct timeval timeout={.tv_sec=udp ? 5 : 2};
    MUST(!setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof(timeout)));
    MUST(!setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout)));
    return fd;
}

/* Transport check for DHCP port exceptions. No synthetic DHCP lease. */
static void udp_ports(int ap){
    int fd=opened(1);
    struct sockaddr_in here=address(ap ? AP : UPLINK,ap ? 67 : 68);
    struct sockaddr_in there=address(ap ? UPLINK : AP,ap ? 68 : 67);
    MUST(!bind(fd,(struct sockaddr *)&here,sizeof(here)));
    MUST(!connect(fd,(struct sockaddr *)&there,sizeof(there)));
    char data[2];
    if(!ap)MUST(send(fd,"sa",2,0)==2);
    MUST(recv(fd,data,sizeof(data),0)==2&&!memcmp(data,"sa",2));
    if(ap)MUST(send(fd,data,2,0)==2);
    close(fd);
}

static void serve(int fd,struct sockaddr_in dst){
    MUST(!bind(fd,(struct sockaddr *)&dst,sizeof(dst)));
    MUST(!listen(fd,4));
    puts("LISTEN_OK");fflush(stdout);
    for(;;){
        struct sockaddr_in from;
        socklen_t n=sizeof(from);
        int c=accept(fd,(struct sockaddr *)&from,&n);
        if(c<0&&(errno==EINTR||errno==EAGAIN))continue;
        MUST(c>=0);
        char ip[INET_ADDRSTRLEN];
        MUST(inet_ntop(AF_INET,&from.sin_addr,ip,sizeof(ip)));
        printf("TCP_FROM %s\n",ip);fflush(stdout);
        unsigned char data[BLOCK];
        for(unsigned i=0;i<sizeof(data);i++)data[i]=(unsigned char)(i*11);
        if(strcmp(ip,UPLINK))data[0]=1;
        MUST(send(c,data,sizeof(data),MSG_NOSIGNAL)==BLOCK);
        close(c);
    }
}

static void echo_server(struct sockaddr_in dst){
    int listener=opened(0);
    MUST(!bind(listener,(struct sockaddr *)&dst,sizeof(dst)));
    MUST(!listen(listener,4));
    puts("ECHO_READY");fflush(stdout);
    for(int i=0;i<2;i++){
        struct sockaddr_in from;
        socklen_t n=sizeof(from);
        int fd=accept(listener,(struct sockaddr *)&from,&n);
        if(fd<0&&(errno==EINTR||errno==EAGAIN)){i--;continue;}
        MUST(fd>=0);
        MUST(from.sin_addr.s_addr==inet_addr(UPLINK));
        struct timeval limit={.tv_sec=25};
        MUST(!setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&limit,sizeof(limit)));
        for(unsigned char expected=1;expected<=2;expected++){
            unsigned char data;
            MUST(recv(fd,&data,1,MSG_WAITALL)==1 && data==expected);
            MUST(send(fd,&data,1,MSG_NOSIGNAL)==1);
        }
        close(fd);
    }
    close(listener);
}

static void keep_session(const char *iface,struct sockaddr_in dst){
    int fd=opened(0);
    MUST(!connect(fd,(struct sockaddr *)&dst,sizeof(dst)));
    char path[96];
    for(unsigned char sent=1;sent<=2;sent++){
        unsigned char data;
        MUST(send(fd,&sent,1,MSG_NOSIGNAL)==1);
        MUST(recv(fd,&data,1,MSG_WAITALL)==1 && data==sent);
        if(sent==1){
            snprintf(path,sizeof(path),"/tmp/%s-open",iface);
            FILE *flag=fopen(path,"wx");
            MUST(flag && !fclose(flag));
            snprintf(path,sizeof(path),"/tmp/%s-continue",iface);
            for(int i=0;access(path,F_OK)&&i<20;i++)sleep(1);
            MUST(!access(path,F_OK));
        }
    }
    close(fd);
}

static unsigned long ms(void){
    struct timespec ts;
    MUST(!clock_gettime(CLOCK_MONOTONIC,&ts));
    return (unsigned long)ts.tv_sec*1000+ts.tv_nsec/1000000;
}

int main(int argc,char **argv){
    char boot[4096]={0};
    FILE *f=fopen("/proc/cmdline","r");
    MUST(f&&fgets(boot,sizeof(boot),f)&&strstr(boot,"sa_wifi_lab=1"));
    fclose(f);
    if(argc==2){
        MUST(!strcmp(argv[1],"udp-ap")||!strcmp(argv[1],"udp-sta"));
        udp_ports(!strcmp(argv[1],"udp-ap"));
        return 0;
    }
    MUST(argc==3);
    int server=!strcmp(argv[1],"serve");
    int burst=!strcmp(argv[1],"burst");
    const char *target=argv[2];
    if(!strcmp(argv[1],"echo-server")){
        MUST(!strcmp(target,WAN));echo_server(address(target,8182));return 0;
    }
    if(!strcmp(argv[1],"keep-eth0")||!strcmp(argv[1],"keep-eth1")){
        MUST(!strcmp(target,WAN));keep_session(argv[1]+5,address(target,8182));return 0;
    }
    int verify=!strcmp(argv[1],"listener-check");
    MUST(server||burst||verify||!strcmp(argv[1],"client"));
    MUST(!strcmp(target,WAN)||!strcmp(target,LAN0)||!strcmp(target,LAN)||!strcmp(target,UPLINK)||!strcmp(target,AP));
    struct sockaddr_in addr=address(target,8181);
    if(server)serve(opened(0),addr);
    unsigned long start=ms();
    int count=burst ? BURST : 1;
    for(int i=0;i<count;i++){
        int fd=opened(0);
        if(connect(fd,(struct sockaddr *)&addr,sizeof(addr))){
            int e=errno;
            if(e==EINPROGRESS||e==ETIMEDOUT||e==ENETUNREACH||e==EHOSTUNREACH)return 2;
            perror("connect");return 1;
        }
        unsigned char response[BLOCK];
        MUST(recv(fd,response,sizeof(response),MSG_WAITALL)==BLOCK);
        if(verify)MUST(response[0]==1);
        for(unsigned j=verify?1:0;j<BLOCK;j++)MUST(response[j]==(unsigned char)(j*11));
        close(fd);
    }
    if(burst)printf("TCP_BURST_OK count=%d bytes=%u guest_ms=%lu\n",count,BLOCK*count,ms()-start);
    else puts(verify?"LISTENER_CONFIRMED":"TCP_OK");
    return 0;
}
