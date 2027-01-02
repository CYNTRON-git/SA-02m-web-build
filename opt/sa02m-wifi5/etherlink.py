"""Explicit Ethernet mode switch. Operates only on a verified static 2ETH pair."""
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import time

from model import MAC, PROFILE, Refusal, check, read, load
from linux import IP, run, private_write

PORTS=('eth0','eth1')
BR='br-sa'
MARK='sa02m-bridge-v1'
DIR=Path('/run/sa02m-etherlink')
INTENT=PROFILE.with_name('ethernet.json')
VARIANT=Path('/etc/sa02m_hw_variant.conf')


def dual():
    try:
        text=VARIANT.read_text(encoding='utf-8')
    except (OSError,UnicodeError):
        return False
    if '\0' in text:
        return False
    settings=re.findall(r'(?m)^[ \t]*SA02M_HW_VARIANT[ \t]*=([^\n]*)$',text)
    return (len(settings)==1 and settings[0].strip() in
            ('sa02m-2eth', '"sa02m-2eth"', "'sa02m-2eth'") and
            all((Path('/sys/class/net')/name/'device').exists() for name in PORTS))


def current_lans(items, two=None, bridge=None):
    """An unplugged cable is not an absent port. Use the board profile and IP config."""
    if two is None:
        two=dual()
    if bridge is None:
        bridge=(Path('/sys/class/net')/BR/'ifalias').is_file() and read(Path('/sys/class/net')/BR/'ifalias')==MARK
    allowed={BR} if two and bridge else set(PORTS if two else PORTS[:1])
    return [row for row in items if row['iface'] in allowed]


def gateway_reserved():
    try:
        config=load()
        return bool(config and config.get('mode')=='gateway')
    except (OSError,Refusal):
        return True


class Ethernet:
    def __init__(self,runner=run):
        self.run=runner

    def records(self,*args):
        return json.loads(self.run(IP,'-j',*args))

    def links(self):
        return {r['ifname']:r for r in self.records('link','show')}

    def static(self,name):
        # An active DHCP client must never configure an enslaved port.
        text=read(Path('/etc/network/interfaces.d')/(name+'.conf'))
        entries=re.findall(r'(?m)^\s*iface\s+'+name+r'\s+inet\s+(\S+)',text)
        return entries==['static']

    def plan(self):
        links=self.links()
        check(BR not in links,'conflict')
        ports={}
        gateway=None
        for name in PORTS:
            item=links.get(name)
            check(item and item.get('link_type')=='ether' and 'UP' in item['flags'],'link')
            check(not item.get('master') and not any(x.get('link')==name for x in links.values()),'conflict')
            check(self.static(name),'dhcp')
            mac=item.get('address','')
            check(MAC.fullmatch(mac),'identity')
            rows=self.records('address','show','dev',name)[0]['addr_info']
            check(not any(x['family']=='inet6' and x.get('scope')!='link' for x in rows),'ipv6')
            rows=[x for x in rows if x['family']=='inet']
            check(len(rows)==1 and not rows[0].get('dynamic') and
                  rows[0].get('valid_life_time',4294967295)==4294967295,'dhcp')
            nic=ipaddress.IPv4Interface((rows[0]['local'],rows[0]['prefixlen']))
            check(8<=nic.network.prefixlen<=30,'conflict')
            ports[name]=dict(mac=mac,address=str(nic),mtu=item['mtu'])
            for route in self.records('-4','route','show','dev',name):
                if route.get('protocol')=='kernel' and route.get('scope')=='link' and route['dst']==str(nic.network):
                    continue
                check(name=='eth0' and gateway is None and route.get('dst')=='default'
                      and route.get('protocol','boot') in ('boot','static') and route.get('gateway'),'route')
                gw=ipaddress.IPv4Address(route['gateway'])
                check(gw in nic.network,'route')
                gateway=dict(ip=str(gw),metric=int(route.get('metric',0)))
        check(ports['eth0']['mtu']==ports['eth1']['mtu'] and
              ports['eth0']['mac']!=ports['eth1']['mac'],'conflict')
        first,second=[ipaddress.IPv4Interface(ports[p]['address']) for p in PORTS]
        check(not first.network.overlaps(second.network),'conflict')
        return dict(ports=ports,gateway=gateway)

    def default(self,plan,name,action):
        if plan['gateway']:
            g=plan['gateway']
            self.run(IP,'-4','route',action,'default','via',g['ip'],'dev',name,
                     'metric',str(g['metric']),code='route')

    def verify(self,plan):
        links=self.links()
        br=links.get(BR,{})
        stp=self.records('-d','link','show','dev',BR)[0].get('linkinfo',{}).get('info_data',{})
        check(stp.get('stp_state')==1 and stp.get('forward_delay')==400,'link')
        check(br.get('ifalias')==MARK and br['address']==plan['ports']['eth0']['mac']
              and 'UP' in br['flags'],'link')
        check({i for i in links if links[i].get('master')==BR}==set(PORTS),'conflict')
        for name in PORTS:
            check(links[name]['address']==plan['ports'][name]['mac'],'identity')
        addr=[a for row in self.records('-4','addr','show','dev',BR)
              for a in row.get('addr_info',[]) if a['family']=='inet']
        check(len(addr)==1 and str(ipaddress.IPv4Interface((addr[0]['local'],addr[0]['prefixlen'])))==
              plan['ports']['eth0']['address'],'link')
        if plan['gateway']:
            check(any(r.get('dst')=='default' and r.get('gateway')==plan['gateway']['ip']
                      and int(r.get('metric',0))==plan['gateway']['metric']
                      for r in self.records('-4','route','show','dev',BR)),'route')

    def merge(self,plan):
        check(self.plan()==plan,'conflict')
        first=plan['ports']['eth0']
        self.run(IP,'link','add','name',BR,'address',first['mac'],'mtu',str(first['mtu']),
                 'type','bridge','stp_state','1','forward_delay','400','hello_time','100','max_age','600')
        try:
            self.run(IP,'link','set','dev',BR,'alias',MARK)
        except Exception:
            self.run(IP,'link','del','dev',BR,'type','bridge')
            raise
        self.run(IP,'link','set','dev',BR,'up')
        for name in reversed(PORTS):
            if name=='eth0':
                self.default(plan,name,'del')
            self.run(IP,'-4','address','del',plan['ports'][name]['address'],'dev',name)
            self.run(IP,'link','set','dev',name,'master',BR)
        self.run(IP,'-4','address','add',first['address'],'brd','+','dev',BR)
        self.default(plan,BR,'add')

    def restore(self,plan):
        links=self.links()
        if BR in links:
            check(links[BR].get('ifalias')==MARK,'rollback')
            check(not any(r.get('master')==BR and n not in PORTS for n,r in links.items()),'rollback')
            self.run(IP,'link','set','dev',BR,'down')
            for name in PORTS:
                if links.get(name,{}).get('master')==BR:
                    self.run(IP,'link','set','dev',name,'nomaster')
            self.run(IP,'link','del','dev',BR,'type','bridge')
        for name in PORTS:
            old=plan['ports'][name]
            current=self.links().get(name,{})
            check(current.get('address')==old['mac'] and not current.get('master'),'rollback')
            self.run(IP,'link','set','dev',name,'up')
            addr=[a for row in self.records('-4','addr','show','dev',name)
                  for a in row.get('addr_info',[]) if a['family']=='inet']
            if not addr:
                self.run(IP,'-4','addr','add',old['address'],'brd','+','dev',name)
            else:
                check(len(addr)==1 and str(ipaddress.IPv4Interface((addr[0]['local'],addr[0]['prefixlen'])))
                      ==old['address'],'rollback')
            if name=='eth0' and not any(r.get('dst')=='default'
                                        for r in self.records('-4','route','show','dev','eth0')):
                self.default(plan,name,'add')
        check(self.plan()==plan,'rollback')


class Bridge:
    """Persist the bridge after verifying the live links and management route."""
    def __init__(self,eth=None,clock=time.monotonic,folder=DIR,intent=INTENT,
                 supported=dual,reserved=gateway_reserved):
        self.eth=eth or Ethernet()
        self.now,self.folder,self.intent=clock,folder,intent
        self.supported,self.reserved=supported,reserved
        self.shared_lock=None
        self.guard_path=folder.parent/'sa02m-pmg24.lock'
        self.ipv6_profile=intent.parent.parent/'sa02m-matter-lan/profile.json'
        self.journal=folder/'transition.json'
        self.lockfile=folder/'active'
        self.state='separate'
        self.broken=False
        self.plan=None
        self.error=''
        self.lock=None
        self.run_at=0
        self.recover_until=clock()+120
        self.recover_at=0
        self.retry_seconds=2
        self.folder.mkdir(exist_ok=True,mode=0o755)
        self.folder.chmod(0o755)
        (folder/'change.lock').touch(mode=0o644,exist_ok=True)
        (folder/'change.lock').chmod(0o644)
        if self.journal.exists() or self.intent.exists():
            self.recover()

    def linked(self,cold=False):
        # The helpers may be installed separately. A persisted br-sa IPv6
        # profile can wait for this bridge at boot, but may not be orphaned by
        # an interactive split. Re-adoption of a verified live bridge is safe.
        if any((self.folder.parent/p).exists() for p in (
                'sa02m-matter-lan/state.json','sa02m-export/active','sa02m-thread/claim')):
            return True
        path=self.ipv6_profile
        if path.is_symlink():
            return True
        if not path.exists():
            return False
        if cold:
            try:
                st=path.lstat()
                if stat.S_ISREG(st.st_mode) and st.st_size<=1024 and not st.st_uid and not st.st_mode & 0o022:
                    return json.loads(path.read_text())!={'v':1,'lan':BR}
            except (OSError,ValueError,RecursionError):
                pass
        return True

    def reserve(self):
        # Keep the same fd through the deferred tick. The CGI can return
        # before addresses move, without a second writer entering meanwhile.
        if self.shared_lock is not None:
            return
        try:
            fd=os.open(self.guard_path,os.O_NOFOLLOW|os.O_RDONLY|os.O_NONBLOCK)
        except FileNotFoundError:
            # The stand-alone Ethernet kit predates the optional radio stack.
            check(self.folder!=DIR or not Path('/opt/sa02m-radio/multipan.py').exists(),'busy')
            return
        except OSError:
            raise Refusal('busy') from None
        try:
            st=os.fstat(fd)
            check(stat.S_ISREG(st.st_mode) and not st.st_uid and st.st_nlink==1
                  and not st.st_mode & 0o022,'busy')
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.shared_lock=fd
        except BaseException as exc:
            os.close(fd)
            if isinstance(exc,OSError):
                raise Refusal('busy') from None
            raise

    def release(self):
        fd,self.shared_lock=self.shared_lock,None
        if fd is not None:
            os.close(fd)

    def own(self):
        lock=(self.folder/'change.lock').open('rb')
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            lock.close()
            raise Refusal('busy') from None
        try:
            self.lockfile.touch()
        except OSError:
            lock.close()
            raise
        self.lock=lock

    def durable(self,plan):
        if plan is None:
            self.intent.unlink(missing_ok=True)
        else:
            staged=self.intent.with_suffix('.staged')
            try:
                private_write(staged,json.dumps(plan))
                with staged.open('rb') as f:
                    os.fsync(f.fileno())
                os.replace(staged,self.intent)
            finally:
                staged.unlink(missing_ok=True)
        fd=os.open(self.intent.parent,os.O_DIRECTORY|os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def recover(self):
        try:
            self.reserve()
        except Refusal:
            self.state='applying'
            self.recover_at=self.now()+2
            return
        try:
            self._recover()
        finally:
            self.release()

    def _recover(self):
        try:
            check(self.supported(),'unsupported')
            if self.lock is None:
                self.own()
            self.error=''
            if self.journal.exists():
                try:
                    saved=json.loads(self.journal.read_text())
                    check(saved.keys()=={'ports','gateway'} and set(saved['ports'])==set(PORTS),'rollback')
                    for name in PORTS:
                        rec=saved['ports'][name]
                        check(MAC.fullmatch(rec['mac']) and type(rec['mtu']) is int,'rollback')
                        ipaddress.IPv4Interface(rec['address'])
                    self.plan=saved
                except (AttributeError,KeyError,ValueError,OSError,TypeError,Refusal):
                    # No proof of release. Keep the interlock for manual repair.
                    self.broken=True
                    self.state,self.error='error','rollback'
                    return
                if self.intent.exists() and json.loads(self.intent.read_text())==self.plan:
                    self.eth.verify(self.plan)
                    self.state='bridge'
                else:
                    self.restore()
                return
            if self.linked(cold=True):
                self.state,self.error='error','busy'
                self.recover_at=self.now()+4
                return
            want=json.loads(self.intent.read_text())
            try:
                current=self.eth.plan()
            except Refusal as exc:
                if str(exc) in ('link','dhcp','route') and self.now()<self.recover_until:
                    self.state='applying'
                    self.recover_at=self.now()+4
                    return
                self.state,self.error='error','conflict'
                return
            if current!=want:
                self.state,self.error='error','conflict'
                return
            self.plan=want
            private_write(self.journal,json.dumps(want))
            self.eth.merge(want)
            self.eth.verify(want)
            self.state='bridge'
        except Exception:
            self.restore('rollback')

    def restore(self,error=''):
        try:
            self.reserve()
            if self.plan and self.linked(cold=True):
                self.state,self.error='restoring','busy'
                self.run_at=self.now()+4
                return
            self._restore(error)
        except Refusal:
            self.state,self.error='restoring','busy'
            self.run_at=self.now()+2
        finally:
            self.release()

    def _restore(self,error=''):
        if self.lock is None:
            # Do not touch state held by another process or a newer controller.
            self.recover_at=self.now()+self.retry_seconds
            self.retry_seconds=min(30,2*self.retry_seconds)
            self.state,self.error='error',error or 'busy'
            return
        try:
            if self.plan and self.lock:
                self.eth.restore(self.plan)
            self.durable(None)
            self.journal.unlink(missing_ok=True)
            self.lockfile.unlink(missing_ok=True)
            if self.lock:
                self.lock.close()
                self.lock=None
            self.state='separate'
            self.plan=None
            self.error=error
            self.retry_seconds=2
        except Exception:
            self.state,self.error='restoring','rollback'
            self.run_at=self.now()+self.retry_seconds
            self.retry_seconds=min(30,self.retry_seconds*2)

    def status(self):
        ip=self.plan['ports']['eth0']['address'].split('/')[0] if self.plan else ''
        busy=self.linked()
        return dict(ok=True,state=self.state,error=self.error or ('busy' if busy else ''),ip=ip,
                    supported=self.supported(),ports=list(PORTS),
                    allowed=self.supported() and not self.broken and not busy and (self.state=='separate' or self.lock is not None)
                    and not self.reserved())

    def submit(self,data,wireless_busy=False):
        check(type(data) is dict and data.keys()=={'bridge'},'invalid')
        op=data.get('bridge')
        if op=='status':
            return self.status()
        check(self.supported(),'unsupported')
        check(not wireless_busy,'busy')
        check(not self.broken,'rollback')
        check(self.shared_lock is None,'busy')
        self.reserve()
        try:
            check(not self.linked(),'busy')
            return self._submit(op)
        except BaseException:
            self.release()
            raise

    def _submit(self,op):
        if op=='apply':
            check(self.state=='separate','busy')
            check(not self.reserved(),'gateway')
            self.own()
            try:
                self.plan=self.eth.plan()
                private_write(self.journal,json.dumps(self.plan))
            except Exception:
                self.plan=None
                self.restore()
                raise
            self.recover_at=0
            self.state,self.error='applying',''
            self.run_at=self.now()+.5
        elif op=='separate':
            check(self.state in ('bridge','error'),'invalid')
            check(not self.reserved(),'gateway')
            check(self.lock is not None,'busy')
            try:
                self.durable(None)
            except OSError:
                if self.intent.exists():
                    raise
                # Removal reached the filesystem. Complete the transition and
                # retry directory sync as part of restoring the original ports.
            self.state='restoring'
            self.run_at=self.now()+.5
        else:
            raise Refusal('invalid')
        return {'ok':True}

    def tick(self):
        if self.state=='error' and (self.lock is None or self.error=='busy') and self.now()>=self.recover_at:
            if self.journal.exists() or self.intent.exists():
                self.recover()
            else:
                self.error,self.state='','separate'
            return
        if self.state=='applying' and self.recover_at:
            if self.now()>=self.recover_at:
                self.recover_at=0
                self.recover()
            return
        if self.state=='applying' and self.now()>=self.run_at:
            try:
                check(self.supported() and not self.reserved() and not self.linked(),'conflict')
                self.eth.merge(self.plan)
                self.eth.verify(self.plan)
                self.durable(self.plan)
                self.state='bridge'
            except Exception:
                # If the directory sync failed after rename, do not leave a
                # durable bridge request behind when the rollback is retried.
                try:
                    self.intent.unlink(missing_ok=True)
                except OSError:
                    pass
                self.restore('rollback')
            finally:
                self.release()
        if self.state=='restoring' and self.now()>=self.run_at:
            self.restore()
