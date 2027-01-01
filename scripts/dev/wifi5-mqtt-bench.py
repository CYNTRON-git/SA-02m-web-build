#!/usr/bin/env python3
"""MQTT v5 / mutual TLS loopback only. Do not interpret this as Wi-Fi speed."""
import json
import math
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(path, size, count, period, points):
    import paho.mqtt.client as mqtt
    context = ssl.create_default_context(cafile=str(path/'cert.pem'))
    context.load_cert_chain(str(path/'cert.pem'),str(path/'key.pem'))
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    name=f'lab/{size}/{period}/'
    received, times, clients = set(), [], []
    warm=threading.Event()
    delivery=threading.Event()
    errors=[]
    byte_count=0

    def receiver(c, u, msg):
        nonlocal byte_count
        try:
            data=json.loads(msg.payload)
            k=data['node'],data['seq']
            require(0<=k[0]<size and 0<=k[1]<count, 'out of window')
            require(not msg.retain and msg.qos==1 and len(data['values'])==points, 'bad message')
            require(msg.topic==name+str(k[0]),'topic')
            require(k not in received,'duplicate')
            received.add(k)
            times.append((time.monotonic_ns()-data['sent'])/1e6)
            byte_count+=len(msg.payload)
            if len(received)==size*count:
                delivery.set()
        except Exception as exc:
            errors.append(type(exc).__name__)
            delivery.set()

    def client(tag, reader=False):
        c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='test-'+tag,protocol=mqtt.MQTTv5)
        c.tls_set_context(context)
        ready=threading.Event()
        def connected(cl,u,flags,code,properties):
            if not code.is_failure:
                ready.set()
        c.on_connect=connected
        if reader:
            c.on_message=receiver
            c.on_subscribe=lambda *_:warm.set()
        c.max_queued_messages_set(32)
        c.connect('127.0.0.1',38883,keepalive=20,clean_start=True)
        c.loop_start()
        clients.append(c)
        require(ready.wait(6),'connect')
        return c

    try:
        main=client('master',True)
        main.subscribe(name+'+',qos=1)
        require(warm.wait(3),'subscription')
        sources=[client(f'node-{i}') for i in range(size)]
        start=time.monotonic()
        sent=[]
        for seq in range(count):
            target=start+seq*period/1000
            time.sleep(max(0,target-time.monotonic()))
            for i,src in enumerate(sources):
                values=[round(20+i+.01*(seq%25)+n*.1,2) for n in range(points)]
                data=dict(node=i, seq=seq, values=values, quality='good',sent=time.monotonic_ns())
                result=src.publish(name+str(i),json.dumps(data,separators=(',',':')),qos=1,retain=False)
                require(result.rc==0,'backpressure')
                sent.append(result)
        require(delivery.wait(10) and not errors, 'delivery')
        for ack in sent:
            ack.wait_for_publish(2)
            require(ack.is_published(),'ack')
        elapsed=time.monotonic()-start
        require(len(received)==size*count,'missing')
        times.sort()
        print(json.dumps(dict(link='isolated loopback MQTTv5 TLS QoS1', peers=size,
                 batch=points, interval_ms=period, delivered=len(received), lost=0,
                 seconds=round(elapsed,3), rx_bytes=byte_count,
                 points_s=round(points*len(received)/max(count*period/1000,elapsed),1),
                 p95_ms=round(times[math.ceil(.95*len(times))-1],2),
                 p99_ms=round(times[math.ceil(.99*len(times))-1],2),
                 max_ms=round(max(times),2))),flush=True)
    finally:
        for c in clients:
            c.disconnect()
            c.loop_stop()


def main():
    require(os.geteuid()!=0 and {f.name for f in Path('/sys/class/net').iterdir()}=={'lo'},
            'run as non-root inside a private network namespace')
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as d:
        root=Path(d)
        subprocess.run(['openssl','req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1',
                        '-nodes','-days','1','-subj','/CN=bench','-addext','subjectAltName=IP:127.0.0.1',
                        '-keyout',str(root/'key.pem'),'-out',str(root/'cert.pem')],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=12)
        conf=root/'mosquitto.conf'
        conf.write_text(f'listener 38883 127.0.0.1\nallow_anonymous false\npersistence false\n'
                        f'cafile {root}/cert.pem\ncertfile {root}/cert.pem\nkeyfile {root}/key.pem\n'
                        'require_certificate true\nuse_identity_as_username true\n')
        broker=subprocess.Popen(['/usr/sbin/mosquitto','-c',str(conf)],stderr=subprocess.DEVNULL)
        try:
            time.sleep(1)
            require(broker.poll() is None,'broker start')
            for size,period in [(1,100),(4,250),(4,100),(8,100),(8,50)]:
                run(root,size,80,period,32)
        finally:
            broker.terminate()
            broker.wait(timeout=5)


if __name__=='__main__':
    main()
