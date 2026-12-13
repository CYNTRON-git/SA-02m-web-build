#!/usr/bin/env python3
"""Build a deterministic public register reference, never a controller update."""
import argparse
import ast
import base64
import hashlib
import json
import re
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = '1.0.8.7'
BASE = 'opt/sa02m-modbus-mqtt/'
NATIVE = 'etc/sa02m-device-templates/'
GIT = 'https://github.com/CYNTRON-git/SA-02m-web-build'
WIKI = 'https://wiki.cyntron.ru/server/web/update/'
INSTRUCTIONS = ('В веб-панели СА‑02м откройте «Управление» → «Обновление». '
                'Скачайте резервную копию настроек. В разделе «Из интернета» нажмите «Проверить». '
                'Если доступна подходящая версия, выберите «Применить» и дождитесь завершения. '
                'Сверьте текущую версию и проверьте опрос на вкладке MQTT.')
NOTICE = ('Справочный каталог для интеграторов. ZIP и файлы JSON не являются прошивкой '
          'или пакетом .sa02m. Их нельзя загружать в окно обновления.')
MR = {1:'6DO8DI',2:'16DO',3:'12AO',4:'6DO',5:'14DI',6:'6AI6AO',7:'12AI',8:'4DO6DI',
      10:'10DIcon',11:'6DO5DI2AO',12:'6AI2AO',15:'4TO6DI'}
def check(condition, msg):
    if not condition:
        raise ValueError(msg)

def enc(obj, pretty=False):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2 if pretty else None,
                      separators=None if pretty else (',', ':'))

def digest(data):
    return hashlib.sha256(data).hexdigest()

def literal(source, name):
    for n in ast.parse(source).body:
        if isinstance(n, (ast.AnnAssign, ast.Assign)):
            key = n.target if isinstance(n, ast.AnnAssign) else n.targets[0]
            if isinstance(key, ast.Name) and key.id == name:
                return ast.literal_eval(n.value)
    raise ValueError(name)

class Source:
    def __init__(self, repo, sha, preview):
        self.root = repo.resolve()
        self.preview = preview
        self.sha = sha
        if not preview:
            check(bool(re.fullmatch('[0-9a-f]{40}',sha)), 'Use a full Git commit SHA')
            check(self.git('rev-parse','--verify',sha+'^{commit}').decode().strip()==sha,'Unknown commit')
            version = self.text('www/network_config/VERSION')
            check([line.strip() for line in version.splitlines() if line and not line.startswith('#')] == [VERSION], 'Wrong release version')
    def git(self,*cmd):
        return subprocess.check_output(['git','-C',str(self.root),*cmd])
    def text(self,path):
        check('..' not in path and not path.startswith('/'),path)
        if self.preview:
            return (self.root / path).read_text('utf8')
        return self.git('show',self.sha+':'+path).decode('utf8')
    def json(self,path):
        return json.loads(self.text(path))

def row(name,title,addr,fmt='u16',bank='input',scale=1,unit='',access='read',note='',enabled=True):
    r = dict(id=name,title=title,address=addr,bank=bank,format=fmt,access=access,enabled=enabled)
    if scale != 1: r['scale'] = scale
    if unit: r['unit'] = unit
    if note: r['note'] = note
    if fmt in ('u32','s32','u64'): r['word_order'] = 'little_endian'
    return r

def normalized(r,parameter=False):
    addr=r.get('address')
    access = ('reference' if parameter or not r.get('enabled',True) or addr is None
              else 'read' if r.get('readonly', True) else 'control')
    out=row(r.get('name') or r['id'], r['title'],addr,r['format'],r['reg_type'],
            r.get('scale',1),r.get('units','').replace('deg C','°C'),access,
            enabled=False if parameter else r.get('enabled',True))
    if out.get('word_order'):
        out['word_order']=r.get('word_order','big_endian')
    for key in ('words','min','max','bit_offset','bit_width','error_value','unsupported_value','offset','round_to','fw'):
        if key in r: out[key]=r[key]
    if r.get('condition'):
        out['depends_on'] = sorted(set(re.findall('[a-zA-Z_][a-zA-Z_0-9]*',r['condition'])) - {'isDefined'})
    if addr is None:
        out['bank']='virtual' if r.get('virtual') else 'command'
        if 'write_address' in r: out['write_address']=r['write_address']
    return out

def prof(key, family, title, note, channels, params=None, **extra):
    check(bool(re.fullmatch('[A-Za-z0-9._-]+',key)) and '..' not in key,key)
    check('diag' not in key and 'deprecated' not in key and 'tenzo' not in key,key)
    return dict(profile=key, family=family, title=title, note=note, channels=channels, parameters=params or [], **extra)

def mr_profiles(src):
    mapping = src.text(BASE+'bridge_mr02m_map.py')
    counts=literal(mapping,'MR02M_MODULE_TYPES')
    types=literal(mapping,'MR02M_TYPE_NAMES')
    check(all(types[k]==v for k,v in MR.items()),'MR profile mismatch')
    files=['do6di8','do16','ao12','do6','di14','ao6ai6','ai12','do4di6','10dicon','6do5di2ao','ai6ao2','4to6di']
    for suffix,code in zip(files,MR):
        key='mr02m-'+suffix
        obj=src.json(NATIVE+key+'.json')
        check(code==obj['device_type_id'] and key==obj['device_type'], key)
        layout = tuple(len(obj['channels'].get(g,[])) for g in ('do','di','ao','ai'))
        check(layout==counts[code],key)
        rows=[]
        parameter=[]
        do,di,ao,ai=layout
        for i in range(1,do+1):
            rows.extend([row(f'do_{i}',f'Выход DO{i}',i,'bit','coil',access='control'),
                         row(f'do_{i}_count',f'DO{i} · число включений',45+2*(i-1),'u32')])
        for i in range(1,di+1):
            rows.extend([row(f'di_{i}',f'Вход DI{i}',17+i),
                         row(f'di_{i}_count',f'DI{i} · импульсы',77+2*(i-1),'u32')])
            for kind,text,start in [('short','короткое нажатие',695),('long','длинное нажатие',711),
                                    ('double','двойное нажатие',727),('shortlong','короткое и длинное нажатия',743),
                                    ('freq','частота',759)]:
                freq=kind=='freq'
                rows.append(row(f'di_{i}_{kind}', f'DI{i} · {text}',start+i-1,unit='Hz' if freq else '',
                                note='В режиме импульсов' if freq else 'В режиме кнопки'))
        for i in range(1,ao+1):
            rows.append(row(f'ao_{i}',f'Уровень диммера {i}' if code==15 else f'Уставка AO{i}',32+i,bank='holding',
                            unit='‰' if code==15 else 'raw',access='control',
                            note='0…1000, включение через DO' if code==15 else '0…1000, на панели × 0,01 В'))
        for i in range(1,ai+1):
            base=400+(i-1)*7
            rows.append(row(f'ai_{i}',f'Вход AI{i}',base+3,'s16','holding',
                           note='По типу датчика и пределам. Температура × 0,1 °C'))
            parameter.append(row(f'ai_type_{i}',f'AI{i} · код датчика',base,bank='holding',
                                 access='control',note='0…42. Изменяет настройки канала'))
            for name,off,title,fmt in [('base',1,'измерение АЦП','s32'), ('cal',4,'смещение','s16'),
                                        ('low',5,'нижний предел','s16'),('high',6,'верхний предел','s16')]:
                parameter.append(row(f'ai_{i}_{name}',f'AI{i} · {title}',base+off,fmt,'holding',
                                     access='reference',enabled=False))
        rows.extend([row('module_type','Код исполнения',0,note='В MQTT публикуется обозначение модели'),
                     row('serial','Серийный номер',270,'u32'),row('uptime_s','Время работы',105,'u32',unit='s'),
                     row('op_days','Наработка',114,bank='holding',unit='дн'),
                     row('mcu_vdd','Напряжение МК',123,bank='holding',scale=0.01,unit='V'),
                     row('mcu_temp','Температура МК',124,'s16','holding',0.1,'°C'),
                     row('mcu_ram_free','ОЗУ свободно',65505,unit='B'),
                     row('mcu_ram_used','ОЗУ занято',65506,unit='B'),
                     row('reset_reason','Причина сброса',65508,note='Младший байт'),
                     row('fw_updates','Число обновлений',65509,'u32')])
        note='Исполнение '+str(code)+'. '+' · '.join(f'{n} {k}' for n,k in zip(layout,('DO','DI','AO','AI')) if n)+'.'
        if ai: note+=' У пользовательской шкалы единицы определяет интегратор.'
        if code==10: note+=' Каналы DI1…10 соответствуют физическим DI5…14.'
        yield prof(key,'ЦИНТРОН','МР-02м '+MR[code],note,rows,parameter)

def dtv_profile(src,labels):
    spec=src.text(BASE+'bridge_dtv_catalog.py')
    rows=[]
    for addr,(name,scale,_type,unit) in literal(spec,'DTV_REGS').items():
        scale={19:0.001,20:0.01}.get(addr,scale)
        fmt='s16' if addr in (*range(1,7),*range(10,16),124) else 'u16'
        title={'mcu_vdd':'Напряжение МК','mcu_temp':'Температура МК'}.get(name) or labels[name]
        rows.append(row(name,title,addr,fmt,scale=scale,unit=unit,note='По составу датчиков' if addr<100 else ''))
    for addr,(name,writable) in literal(spec,'DTV_COILS').items():
        rows.append(row(name,labels[name],addr,'bit','coil',access='control' if writable else 'read'))
    rows.extend([row('ext_temp_mode','Тип внешнего датчика',6,bank='holding'),row('uptime_s','Время работы',105,'u32',unit='s')])
    return prof('dtv-sensor','ЦИНТРОН','ДТВ-RS-485 · датчик микроклимата',
                'Доступность каналов зависит от установленных датчиков. Масштабы ZMOD указаны для ПО от 1.0.2.4.',rows)

def ce_profile(src, labels):
    rows=[]
    for prefix,phases,base,fmt,scale,unit in [('voltage',('a','b','c'),500,'u16',0.1,'V'),
        ('voltage',('ab','bc','ca'),506,'u16',0.1,'V'),('current',('a','b','c','n'),510,'u16',0.001,'A'),
        ('power',('a','b','c','total'),518,'s32',1,'W'),('reactive',('a','b','c','total'),526,'s32',1,'var'),
        ('apparent',('a','b','c','total'),534,'s32',1,'VA'),('pf',('a','b','c','total'),543,'s16',0.001,'')]:
        for i,p in enumerate(phases):
            name=prefix+'_'+p
            note=('При 65534 используется Input '+str(514+i)+' × 0,1 А' if prefix=='current' else '')
            rows.append(row(name,labels[name],base+i*(2 if fmt=='s32' else 1),fmt,scale=scale,unit=unit,
                            note=note,enabled=prefix!='apparent'))
    rows.extend([row('frequency','Частота',542,scale=0.01,unit='Hz'),row('asic_temp','Температура ASIC',547,'s16',unit='°C')])
    for i,t in enumerate(('active_import','active_export','reactive_import','reactive_export','apparent',
                          'active_import_a','active_import_b','active_import_c')):
        name='energy_'+t
        rows.append(row(name,labels[name],580+4*i,'u64',unit=('Wh','Wh','varh','varh','VAh','Wh','Wh','Wh')[i],
                        enabled=i<5,note='По настройке фазного учёта' if i>=5 else ''))
    rows.extend([row('uptime_s','Время работы',105,'u32',unit='s'),row('mcu_vdd','Напряжение МК',123,scale=0.01,unit='V'),
                 row('mcu_temp','Температура МК',124,'s16',scale=0.1,unit='°C')])
    return prof('ce02m3','ЦИНТРОН','СЭ-02м-3 · трёхфазный счётчик',
                'Карта для ПО от 1.0.7.11. Прибор уже учитывает коэффициенты трансформаторов тока. '
                'Пофазный импорт энергии и полная мощность по умолчанию выключены.',rows)

def profiles(src):
    products=src.json('tools/wb_profiles/products.json')
    selection=src.json('tools/wb_profiles/selection.json')
    index=src.json(BASE+'wb_profiles.json')
    check(set(index)=={p for pp in products.values() for p in pp} and len(index)==52,'Unexpected WB selection')
    js=src.text('www/network_config/static/js/mqtt.js')
    labels=dict(re.findall(r"\{key:\s*'([^']+)',\s*label:\s*'([^']+)'",js))
    pi=src.json(BASE+'templates/config-pi02m.json')['device']
    result=[prof('pi02m','ЦИНТРОН',pi['title'],'Диагностика ПИ-02м по Modbus TCP, штатно порт 9999 и адрес 1. '
                 'На прозрачном порту COM5 опрашивается подключённый модуль со своим адресом.',
                 [normalized(c) for c in pi['channels']]),dtv_profile(src,labels),ce_profile(src,labels),*mr_profiles(src)]
    for key,meta in sorted(index.items()):
        data=src.json(BASE+'templates/config-'+key+'.json')
        dev=data['device']
        check(dev.get('wb_profile') and dev['device_type']==key,key)
        ch=[normalized(c) for c in dev['channels']]
        params=[normalized(c,True) for c in dev.get('parameters',[])]
        check((len(ch),len(params))==(meta['channels'],meta['parameters']),key)
        note='Параметры приведены для справки. Доступность зависит от версии ПО и режима.'
        if key.startswith('wbio-'): note='Для подключения через WB-MIO. Проверьте номер слота и смещение регистров.'
        hw=[dict(signature=h['signature'],**({'fw':h['fw']} if h.get('fw') else {})) for h in meta['hw']]
        result.append(prof(key,'Wiren Board',meta['title'],note,ch,params,hardware=hw,
                           products=[k for k,v in products.items() if key in v]))
    for k in ('channels','parameters'):
        check(sum(len(p[k]) for p in result if p['family']=='Wiren Board')==selection[k], k)
    check(len(result)==67 and len(set(p['profile'] for p in result))==67,'Missing profiles')
    return result, selection['revision']

def make_files(src):
    docs,revision=profiles(src)
    source='preview' if src.preview else src.sha
    catalog=dict(version=VERSION,source=source,wb_revision=revision,notice=NOTICE,update=INSTRUCTIONS,
                 main=GIT+'/tree/main',manual=WIKI,profiles=[])
    files={}
    data=[]
    for p in docs:
        dest='profiles/'+p['profile']+'.json'
        payload=enc(dict(version=VERSION,**p),True).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
        data.append(payload)
        raw=(payload+'\n').encode()
        files[dest]=raw
        catalog['profiles'].append(dict(profile=p['profile'],family=p['family'],title=p['title'],file=dest,
                                      channels=len(p['channels']),parameters=len(p['parameters']),sha256=digest(raw)))
    files['catalog.json']=(enc(catalog,True)+'\n').encode()
    logo=src.text('www/network_config/static/logo-vector_cyntron.svg')
    check(not re.search(r'script|href|foreignObject|onload',logo,re.I),'Unexpected logo')
    html=(HERE/'reference.html').read_text()
    for key,value in {'LOGO':base64.b64encode(logo.encode()).decode(), 'NOTICE':NOTICE,'UPDATE':INSTRUCTIONS,
                      'VERSION':VERSION,'MAIN':GIT+'/tree/main','MANUAL':WIKI,
                      'SOURCE':source,'REVISION':revision,
                      'DATA':'[\n'+'\n,\n'.join(data)+'\n]'}.items():
        html=html.replace('@@'+key+'@@',value)
    files['index.html']=html.encode()
    files['README.txt']=(
        f'ЦИНТРОН  /  СА-02м  /  {VERSION}\nСправочник регистров Modbus\n\n'
        'Распакуйте ZIP и откройте index.html в браузере. Поиск работает без сети.\n'
        'catalog.json содержит перечень профилей и контрольные суммы файлов в profiles/.\n'
        'Включены 52 профиля Wiren Board и 15 профилей ЦИНТРОН.\n\n'
        +NOTICE+'\n\n'+INSTRUCTIONS+'\n'+WIKI+'\n'+GIT+'/tree/main\n\n'
        'Версия исходных данных СА-02м  '+source+'\n'
        'Данные регистров устройств Wiren Board  https://github.com/wirenboard/wb-mqtt-serial/tree/'+revision+'/templates\n'
        'Возможность записи указана со стороны СА-02м. Соответствие модели и версии проверяйте на оборудовании.\n').encode()
    for k,data in files.items():
        check(not re.search(rb'(?i)(?:/Users/|/Volumes/|BEGIN [^\n]*PRIVATE KEY|password[\s":=]+|192\.168\.1\.|127\.0\.0\.1|\.ed25519|/etc/sa02m|_secret[":=])',data),'Unexpected private field in '+k)
    files['SHA256SUMS']=''.join(f'{digest(v)}  {k}\n' for k,v in sorted(files.items())).encode()
    return files,catalog

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--repo', type=Path,required=True)
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--sha')
    mode.add_argument('--preview',action='store_true')
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--playwright-dir',type=Path)
    args=ap.parse_args()
    path=args.out.resolve()
    src=Source(args.repo,args.sha,args.preview)
    files,catalog=make_files(src)
    path.mkdir(parents=True,exist_ok=True)
    check(not any(path.iterdir()),'Choose a new empty output directory')
    stem=('PREVIEW-' if src.preview else '')+f'SA-02m-{VERSION}-registers'
    archive=path/(stem+'.zip')
    with zipfile.ZipFile(archive,'x') as z:
        for name,data in sorted(files.items()):
            entry=zipfile.ZipInfo(name,(2026,12,13,0,0,0))
            entry.external_attr=0o100644 << 16
            entry.create_system=3
            z.writestr(entry,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    with zipfile.ZipFile(archive) as z:
        check(z.testzip() is None and sorted(z.namelist())==sorted(files),'ZIP validation failed')
        for line in z.read('SHA256SUMS').decode().splitlines():
            expected,member=line.split('  ',1)
            check(digest(z.read(member))==expected,member)
        for item in catalog['profiles']:
            check(item['sha256']==digest(z.read(item['file'])),item['file'])
        (path/(stem+'.html')).write_bytes(z.read('index.html'))
    pw=(args.playwright_dir or args.repo/'scripts/dev/node_modules/playwright').resolve()
    subprocess.run(['node',str(HERE/'validate.mjs'),str(path/(stem+'.html')),str(pw),digest(files['profiles/wb-mr6c.json'])],check=True)
    h=digest(archive.read_bytes())
    (path/(archive.name+'.sha256')).write_text(h+'  '+archive.name+'\n')
    print(enc(dict(file=str(archive),sha256=h,bytes=archive.stat().st_size,source=catalog['source'],
                   profiles=len(catalog['profiles']),channels=sum(p['channels'] for p in catalog['profiles']),
                   parameters=sum(p['parameters'] for p in catalog['profiles'])),True))
if __name__=='__main__':
    main()
