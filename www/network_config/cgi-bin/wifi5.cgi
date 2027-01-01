#!/bin/bash
export PATH=/usr/bin:/bin
printf 'Content-Type: application/json; charset=UTF-8\r\nCache-Control: no-store\r\n\r\n'
reject() {
    printf '{"ok":false,"error":"%s"}\n' "$1"
    exit 0
}
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh" || reject unavailable
web_session_check_cookie || reject unauthorized
case "${REQUEST_METHOD:-}" in
    GET) ;;
    POST) web_csrf_validate || reject csrf ;;
    *) reject invalid ;;
esac

python3.12 -IB - 3<&0 <<'PY' || reject unavailable
import json,os,socket,signal
signal.alarm(5)
secure=os.getenv('HTTPS')=='on'
def unique(pairs):
    d=dict(pairs)
    if len(d)!=len(pairs):raise ValueError
    return d
def call():
    size=os.getenv('CONTENT_LENGTH','')
    if os.getenv('QUERY_STRING'):raise ValueError
    if os.environ['REQUEST_METHOD']=='GET':
        if size not in ('','0'):raise ValueError
        data={'action':'status'}
    else:
        if not size.isdecimal() or not 1<=int(size)<=2047:raise ValueError
        if os.getenv('CONTENT_TYPE','').split(';',1)[0].strip().lower()!='application/json':raise ValueError
        with os.fdopen(3,'rb') as f:body=f.read(int(size))
        if len(body)!=int(size):raise ValueError
        data=json.loads(body.decode(),object_pairs_hook=unique)
        if type(data) is not dict or data.get('action') not in ('scan','connect','sharing','pause','resume','forget'):raise ValueError
        if not secure and (data['action']=='connect' or 'passphrase' in data):
            return {'ok':False,'error':'https_required'}
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect('/run/sa02m-wifi5.sock')
        sock.sendall(json.dumps(data,allow_nan=False,separators=(',',':')).encode()+b'\n')
        with sock.makefile('rb') as f:reply=f.readline(65536)
        if not reply.endswith(b'\n'):raise OSError
        result=json.loads(reply)
        result['secure']=secure
        return result
try:
    reply=call()
except (ValueError,TypeError,RecursionError):
    reply={'ok':False,'error':'invalid'}
except OSError:
    reply={'ok':False,'error':'unavailable'}
print(json.dumps(reply,ensure_ascii=True,separators=(',',':')))
PY
