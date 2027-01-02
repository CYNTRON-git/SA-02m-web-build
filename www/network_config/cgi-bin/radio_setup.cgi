#!/bin/bash
export PATH=/usr/bin:/bin
printf 'Content-Type: application/json; charset=UTF-8\r\nCache-Control: private, no-store\r\n\r\n'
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
import json, os, signal, socket
signal.alarm(22)


def unique(pairs):
    if len(dict(pairs))!=len(pairs):
        raise ValueError
    return dict(pairs)


def call():
    query=os.getenv('QUERY_STRING','')
    size=os.getenv('CONTENT_LENGTH','')
    if os.environ['REQUEST_METHOD']=='GET':
        if size not in ('','0') or query not in ('bridge','catalog','thread','lan'):
            raise ValueError
        body={'action':'catalog' if query=='catalog' else 'status'}
    else:
        if query not in ('bridge','thread','lan') or not size.isdecimal() or not 1<=int(size)<=2048:
            raise ValueError
        if os.environ.get('CONTENT_TYPE','').partition(';')[0].strip().lower()!='application/json':
            raise ValueError
        with os.fdopen(3,'rb') as f:
            raw=f.read(int(size))
        if len(raw)!=int(size):
            raise ValueError
        body=json.loads(raw,object_pairs_hook=unique)
        actions={'bridge':('save','open','close','reset','cancel_start'),'lan':('enable','disable'),'thread':('configure','remove')}
        if type(body) is not dict or body.get('action') not in actions[query]:
            raise ValueError
        if body['action']=='open' and os.getenv("HTTPS")!='on':
            return {'ok':False,'error':'https_required'}
    if query in ('lan','thread'):
        path='/run/sa02m-radio-setup.sock'
        data=json.dumps(dict(target=query,data=body),allow_nan=False,separators=(',',':')).encode()
        if len(data)>1535:
            raise ValueError
    else:
        path='/run/sa02m-export.sock'
        data=json.dumps(body,allow_nan=False,separators=(',',':')).encode()
    with socket.socket(socket.AF_UNIX) as cli:
        cli.settimeout(18)
        cli.connect(path)
        cli.sendall(data+b'\n')
        with cli.makefile('rb') as src:
            output=src.readline(524288)
    if not output.endswith(b'\n'):
        raise ValueError
    result=json.loads(output,object_pairs_hook=unique)
    if body['action']!='open':
        result.pop('code',None)
        result.pop('qr',None)
    result['secure']=os.getenv('HTTPS')=='on'
    return result


try:
    reply=call()
except (ValueError,TypeError,RecursionError):
    reply={'ok':False,'error':'invalid'}
except OSError:
    reply={'ok':False,'error':'unavailable'}
print(json.dumps(reply,allow_nan=False,separators=(',',':')))
PY
