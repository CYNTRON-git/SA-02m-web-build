#!/usr/bin/python3.12 -IB
"""One socket-activated broker for a dedicated 5 GHz USB station."""
import json
import os
from pathlib import Path
import pwd
import signal
import socket
import struct
import sys
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import linux
from model import selected_lans, RUN, Refusal, check, decode, load, request, save, scan

ERRORS={'invalid','denied','unavailable','busy','timeout','driver','firmware','dependencies',
        'identity','conflict','authentication','dhcp','unreachable','rollback','unsupported',
        'link','gateway','route','ipv6'}
DEPS=(linux.IP,linux.CLI,linux.IW,linux.NFT,linux.DHCP,linux.WPA,linux.HOOK)


def code(error):
    return str(error) if isinstance(error,Refusal) and str(error) in ERRORS else 'unavailable'


def devices():
    rows=scan()
    if rows and any(not os.access(file,os.X_OK) for file in DEPS):
        rows=[dict(row,issue=row['issue'] or 'dependencies') for row in rows]
    return rows


class Controller:
    def __init__(self,driver=linux.Station,inspect=devices,clock=time.monotonic,store=save,
                 fetch=load,settle=time.sleep):
        self.bridge=None
        self.driver,self.inspect,self.now,self.store=driver,inspect,clock,store
        self.settle=settle
        self.fetch=fetch
        self.lock=threading.RLock()
        self.op=None
        self.chosen=None
        self.bound=None
        self.cleanup=False
        self.stop_file=linux.RUN/'disabled' if driver is linux.Station else None
        self.guard=linux.lan_guard if driver is linux.Station else lambda *a:None
        self.link=None
        self.ready=None
        self.last_scan=-100
        self.retry=0
        self.delay=5
        self.bad=0
        self.check_at=0
        self.hold=False
        self.busy=False
        self.scan_device=None
        self.info=dict(state='absent',error='',networks=[],scan_adapter='',active=None)
        try:
            self.saved=fetch()
            if self.stop_file and self.stop_file.exists():
                self.hold=True
                self.info.update(state='error',error='denied')
            elif self.saved and not self.saved['enabled']:
                self.info.update(state='paused')
        except (OSError,Refusal):
            self.saved=None
            self.hold=True
            self.info.update(state='error',error='denied')

    def update(self,**kwargs):
        with self.lock:
            self.info.update(kwargs)

    def selected(self,ident):
        hits=[d for d in self.inspect() if d['id']==ident]
        check(len(hits)==1,'identity')
        check(not hits[0]['issue'],hits[0]['issue'])
        return hits[0]

    def submit(self,data):
        if 'bridge' in data:
            with self.lock:
                check(self.bridge is not None,'unsupported')
                return self.bridge.submit(data,self.busy)
        action,arg=request(data)
        with self.lock:
            if action=='status':
                if self.scan_device and (self.now()-self.last_scan>60 or self.scan_device not in self.inspect()):
                    self.scan_device=None
                    self.update(networks=[],scan_adapter='')
                rows=[{k:r[k] for k in ('id','name','driver','iface','issue')} for r in self.inspect()]
                pub={k:v for k,v in self.saved.items() if k!='passphrase'} if self.saved else None
                if self.info['state'] in ('absent','ready') and not self.busy:
                    self.info['state']='ready' if rows else 'absent'
                return dict(ok=True,profile=pub,adapters=rows,busy=self.busy,lans=linux.lans(),**self.info)
            check(not self.busy and not self.cleanup,'busy')
            check(not self.bridge or self.bridge.state in ('bridge','separate') or
                  (self.bridge.state=='error' and action in ('pause','forget')),'busy')
            if action=='sharing':
                check(self.link and self.saved and self.saved.get('mode') in ('local','gateway')
                      and self.info['state']=='online','unavailable')
                self.chosen=self.selected(self.saved['adapter'])
            if self.bridge:
                proposed=arg if action=='sharing' else (
                    selected_lans(arg) if action=='connect' else [])
                check(all(entry in [dict(iface=k['iface'],cidr=k['cidr']) for k in linux.lans()]
                          for entry in proposed),'conflict')
            check(not self.hold or action in ('forget','pause'),'denied')
            if action=='scan':
                check(not self.link and self.now()-self.last_scan>=10,'busy')
                self.scan_device=self.selected(arg)
                self.last_scan=self.now()
            if action=='connect':
                self.chosen=self.selected(arg['adapter'])
            if action in ('pause','resume'):
                check(self.saved is not None,'unavailable')
            if action=='resume':
                self.chosen=self.selected(self.saved['adapter'])
            self.busy=True
            self.op=(action,arg)
            return {'ok':True}

    def drop(self):
        self.cleanup=True
        self.update(active=None)
        try:
            self.guard(self.saved)
        finally:
            if self.link:
                self.link.close()
                self.link=None
                self.bound=None
        self.cleanup=False

    def attach(self,p,chosen=None):
        self.update(state='connecting')
        device=self.selected(p['adapter'])
        check(chosen is None or chosen==device,'identity')
        self.bound=device
        self.link=self.driver(device)
        first=self.link.connect(p)
        self.update(state='checking')
        self.settle(1)
        active=self.link.health()
        check(active['ip']==first['ip'] and active['adapter']==p['adapter'],'identity')
        check(self.selected(p['adapter'])==device,'identity')
        if p.get('mode')=='gateway':
            self.link.share(True)
            self.guard(p,device)
            active['shared']=True
            active['shared_lans']=[r['iface'] for r in getattr(self.link,'shared_lans',selected_lans(p))]
        self.bad=0
        self.check_at=self.now()+15
        self.ready=self.now()
        self.update(active=active,state='online')

    def mark_ports(self):
        if not self.bridge:
            return
        marker=self.bridge.folder/'shared'
        if self.saved and self.saved.get('mode')=='gateway':
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    def persist(self,value):
        try:
            self.store(value)
        except OSError:
            # The atomic rename might have succeeded before a directory fsync failed.
            # Restore the previous bytes, then independently verify the durable view.
            try:
                if self.fetch()!=self.saved:
                    self.store(self.saved)
            except (Refusal,OSError):
                pass
            try:
                check(self.fetch()==self.saved,'rollback')
            except (Refusal,OSError):
                self.hold=True
                self.saved=None
                raise Refusal('rollback') from None
            raise
        with self.lock:
            self.saved=value
            self.mark_ports()

    def validate_lan_roles(self,p):
        if self.bridge and p.get('mode')=='gateway':
            from etherlink import dual
            allowed={'br-sa'} if self.bridge.state=='bridge' else (
                {'eth0','eth1'} if dual() else {'eth0'})
            check(all(row['iface'] in allowed for row in selected_lans(p)),'conflict')

    def sharing(self,rows):
        old=self.saved
        check(self.link and self.bound==self.chosen==self.selected(old['adapter']),'identity')
        candidate={k:v for k,v in old.items() if k not in ('lan','lan_cidr','lans')}
        candidate['mode']='gateway' if rows else 'local'
        if rows:
            candidate['lans']=rows
        self.validate_lan_roles(candidate)
        try:
            self.link.reconfigure(candidate)
            self.guard(candidate,self.bound)
            self.persist(candidate)
        except Exception:
            try:
                self.link.reconfigure(old)
                self.guard(old,self.bound)
            except Exception:
                self.drop()
                raise Refusal('rollback') from None
            raise
        self.check_at=self.now()
        self.update(active=dict(self.info['active'],shared=bool(rows),
                                shared_lans=[r['iface'] for r in rows]))

    def work(self,action,arg):
        self.update(error='')
        if action=='sharing':
            self.sharing(arg)
            return
        if action=='scan':
            self.update(state='scanning',networks=[],scan_adapter=arg)
            check(self.scan_device==self.selected(arg),'identity')
            temp=self.driver(self.scan_device)
            try:
                self.update(networks=temp.discover(),state='ready')
            finally:
                temp.close()
            return
        if action in ('pause','forget'):
            self.scan_device=None
            self.hold=True
            value=None if action=='forget' else dict(self.saved,enabled=False)
            try:
                if self.stop_file:
                    linux.private_write(self.stop_file,'pending pause or removal')
            finally:
                try:
                    self.drop()
                finally:
                    self.persist(value)
            self.guard(value)
            if self.stop_file:
                self.stop_file.unlink(missing_ok=True)
            self.hold=False
            self.update(networks=[],scan_adapter='',state='paused' if self.saved else 'ready')
            return
        candidate=arg if action=='connect' else dict(self.saved,enabled=True)
        self.validate_lan_roles(candidate)
        old=self.saved
        previous=self.bound
        if self.chosen is not None:
            check(self.chosen==self.selected(candidate['adapter']),'identity')
        self.drop()
        try:
            self.attach(candidate,self.chosen)
            if action!='automatic':
                if candidate.get('mode')!='gateway':
                    self.guard(candidate)
                self.persist(candidate)
                self.delay=5
            self.retry=0
        except Exception as error:
            self.drop()
            self.retry=self.now()+self.delay
            self.delay=min(120,2*self.delay)
            if action=='connect' and old and old['enabled'] and not self.hold and previous:
                self.update(state='rollback',error=code(error))
                try:
                    self.attach(old,previous)
                    self.update(error=code(error))
                    return
                except Exception:
                    self.drop()
                    raise Refusal('rollback') from None
            raise

    def step(self):
        now=self.now()
        with self.lock:
            args,self.op=self.op,None
            if self.bridge and not args:
                self.bridge.tick()
                if self.bridge.state not in ('separate','bridge'):
                    return
            if not args:
                if self.cleanup:
                    args=('cleanup',None)
                elif self.hold:
                    return
                elif self.link:
                    if now<self.check_at:
                        return
                    args=('check',None)
                elif self.saved and self.saved['enabled'] and now>=self.retry:
                    if not any(r['id']==self.saved['adapter'] and not r['issue'] for r in self.inspect()):
                        self.update(state='absent',active=None)
                        return
                    args=('automatic',None)
                else:
                    return
                self.busy=True
        try:
            if args[0]=='cleanup':
                self.drop()
                if not self.saved or not self.saved['enabled']:
                    if self.stop_file:
                        self.stop_file.unlink(missing_ok=True)
                    self.hold=False
                    self.update(state='paused' if self.saved else 'ready')
                return
            if args[0]=='check':
                self.validate_lan_roles(self.saved)
                active=self.link.health()
                if self.saved.get('mode')=='gateway':
                    self.link.share(True)
                    active['shared']=True
                    active['shared_lans']=[r['iface'] for r in getattr(self.link,'shared_lans',selected_lans(self.saved))]
                self.update(active=active,state='online',error='')
                self.check_at=now+15
                self.bad=0
                if now-self.ready>=60:
                    self.delay=5
            else:
                self.work(*args)
        except Exception as err:
            failure=code(err)
            if args[0]=='check':
                if self.link and getattr(self.link,'shared',False):
                    try:
                        self.link.share(False)
                    except (OSError,Refusal):
                        failure='conflict'
                self.bad+=1
                if self.bad<3 and failure in ('authentication','unreachable','timeout'):
                    self.update(state='checking',active=None,error=failure)
                    self.check_at=now+3
                    return
                try:
                    self.drop()
                except Exception:
                    self.cleanup=True
                self.retry=now+self.delay
                self.delay=min(120,self.delay*2)
            if args[0]=='sharing' and self.link and self.info['active']:
                self.update(error=failure)
            else:
                self.update(state='error',error=failure,active=None)
        finally:
            with self.lock:
                self.chosen=None
                self.busy=False

    def keep_alive(self):
        return bool((self.bridge and self.bridge.state!='separate') or self.busy or self.cleanup or self.link or
                    (self.scan_device and self.now()-self.last_scan<=60 and self.scan_device in self.inspect())
                    or (self.saved and self.saved['enabled'] and
                    any(d['id']==self.saved['adapter'] and not d['issue'] for d in self.inspect())))


def serve(peer,controller):
    peer.settimeout(1)
    try:
        _,uid,_=struct.unpack('3i',peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        check(uid in (0,pwd.getpwnam('www-data').pw_uid),'denied')
        with peer.makefile('rb') as f:
            line=f.readline(2049)
            check(line.endswith(b'\n') and len(line)<=2048)
            reply=controller.submit(decode(line))
    except Exception as err:
        reply=dict(ok=False,error=code(err))
    peer.sendall(json.dumps(reply,separators=(',',':')).encode()+b'\n')


def main():
    check(os.geteuid()==0 and os.environ.get('LISTEN_PID')==str(os.getpid())
          and os.environ.get('LISTEN_FDS')=='1','denied')
    os.umask(0o077)
    from etherlink import Bridge
    controller=Controller()
    controller.bridge=Bridge()
    controller.mark_ports()
    if not controller.hold:
        controller.guard(controller.saved)
    linux.clear_owned()
    stop=threading.Event()
    crashed=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())

    def run():
        try:
            while not stop.is_set():
                controller.step()
                stop.wait(.5)
        except Exception:
            crashed.set()
        finally:
            stop.set()
            try:
                controller.drop()
                # During cold boot the saved intent may be waiting for ifupdown.
                if controller.bridge.state in ('applying','restoring') and not controller.bridge.recover_at:
                    controller.bridge.restore()
            except Exception:
                crashed.set()

    thread=threading.Thread(target=run)
    thread.start()
    deadline=time.monotonic()+4
    try:
        with socket.socket(fileno=3) as server:
            server.settimeout(.5)
            while not stop.is_set():
                try:
                    peer,_=server.accept()
                    with peer:
                        serve(peer,controller)
                    deadline=time.monotonic()+4
                except OSError:
                    pass
                if time.monotonic()>deadline and not controller.keep_alive():
                    break
    finally:
        stop.set()
        thread.join()
    if crashed.is_set():
        raise SystemExit(1)


if __name__=='__main__':
    main()
