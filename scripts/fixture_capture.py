"""Bounded, value-free JSON wire fixtures. Never archive raw MCP responses.

Capture actual tool calls before assertions so drift and errors survive a failed
run. Fixtures preserve JSON structure and representative container variants;
all scalar values are synthetic except explicitly enumerated protocol states.
"""
import datetime as dt
import hashlib
import json
import re
import uuid
from pathlib import Path

SAFE_KEY = re.compile(r'^[A-Za-z_$][A-Za-z0-9_$.-]{0,95}$')
SAFE_STATES = frozenset({'preview','created','submitted','deleted','received','acknowledged','ready','confirmed','uncertain','rejected','session','key','Garmin Connect','Geekist','zip','fit','unknown','base64','WRITE_CONSENT_REQUIRED','SESSION_RECONNECT_REQUIRED','WRITE_SOURCE_SESSION_REQUIRED','CONFIRMATION_INVALID','INVALID_ARGUMENTS','INVALID_REQUEST','RATE_LIMITED','GARMIN_REQUEST_FAILED','FEEDBACK_UNAVAILABLE','UPSTREAM_BUDGET_EXCEEDED','FIT_FILE_CHANGED'})


def sanitise(value, *, depth=0, field='', budget=None):
    if budget is None:
        budget = [12000]
    budget[0] -= 1
    if value is None or isinstance(value, bool):
        return value if value is None or field in {'ok','isError'} else False
    if isinstance(value, (int,float)):
        return 0
    if isinstance(value,str):
        return value if field in {'status','code','outcome','source','publisher','format','encoding','readSource','writeAccessReason'} and value in SAFE_STATES else '<redacted>'
    if depth>=12 or budget[0]<=0:
        return [] if isinstance(value,list) else {}
    if isinstance(value,list):
        variants={}
        for item in value[:100]:
            if budget[0]<=0: break
            sample=sanitise(item,depth=depth+1,field=field,budget=budget)
            key=json.dumps(sample,sort_keys=True,separators=(',',':'))
            variants.setdefault(key,sample)
            if len(variants)>=8: break
        return list(variants.values())
    if isinstance(value,dict):
        result={}
        dynamic=0
        for key,item in list(value.items())[:250]:
            if budget[0]<=0: break
            # No UUIDs, paths, addresses, opaque tokens, or free-text keys.
            if not SAFE_KEY.fullmatch(key) or re.fullmatch(r'[A-Za-z0-9_-]{32,}',key) or key in {'__proto__','constructor','prototype'}:
                dynamic+=1; key=f'<dynamic-key-{dynamic}>'
            result[key]=sanitise(item,depth=depth+1,field=key,budget=budget)
        return result
    return '<redacted>'


class Recorder:
    def __init__(self, path=None):
        self.path=Path(path) if path else None
        self.cases={}
        self.revision=None
        self.scope='unassigned'
        self.authentication='not_started'
        self.run_id=str(uuid.uuid4())
        self.receipts=[]

    def receipt(self, method, path, status, headers, started):
        # IDs are opaque lookups, not credentials. Never retain URL queries,
        # request bodies, cookies, bearer tokens or arbitrary headers.
        ray=headers.get('CF-Ray','')
        request_id=headers.get('X-Geekist-Request-Id','')
        row={'runId':self.run_id,'startedAt':started,'completedAt':dt.datetime.now(dt.timezone.utc).isoformat(),'method':method,'path':path.split('?',1)[0],'httpStatus':status}
        if re.fullmatch(r'[0-9a-fA-F]{16,32}(?:-[A-Z]{3})?',ray):row['cfRay']=ray
        if re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',request_id):row['requestId']=request_id
        self.receipts.append(row)
        self.flush()
        return row

    def record(self,name,args,result,*,wire=None):
        if self.path is None:return
        value=result.get('structuredContent') if isinstance(result,dict) else None
        blocks=[]
        for block in result.get('content',[]) if isinstance(result,dict) else []:
            if block.get('type')=='text':
                try: parsed=json.loads(block.get('text',''))
                except (ValueError,TypeError): parsed='<redacted>'
                blocks.append({'type':'text','text':json.dumps(sanitise(parsed),sort_keys=True)})
            else:blocks.append({'type':'<non-text>'})
        case={'tool':name,'scope':self.scope,'arguments':sanitise(args),'response':{'isError':bool(result.get('isError',False)),'content':blocks},'transport':wire or {}}
        if value is not None:case['response']['structuredContent']=sanitise(value)
        # Metadata values can contain OAuth challenges or identifiers. Retain
        # only their structural form, not bearer tokens or session material.
        if '_meta' in result:case['response']['_meta']=sanitise(result['_meta'])
        canonical=json.dumps(case,sort_keys=True,separators=(',',':'))
        key=hashlib.sha256(canonical.encode()).hexdigest()
        self.cases.setdefault(key,case)
        self.flush()

    def flush(self):
        if self.path is None:return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix('.tmp')
        temp.write_text(json.dumps({'format':'mcp-redacted-wire-fixtures-v1','observedAt':dt.datetime.now(dt.timezone.utc).isoformat(),'revision':self.revision,'authentication':self.authentication,'runId':self.run_id,'requestReceipts':self.receipts,'provenance':'live demo MCP; scalar values redacted; bounded representative JSON variants','cases':list(self.cases.values())},indent=2,sort_keys=True)+'\n')
        temp.replace(self.path)
