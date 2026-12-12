#!/usr/bin/env python3
"""Black-box public MCP audit. No private source, no customer payload logging.

Run against the dedicated review/demo account only. Never use an owner account.
Credentials are supplied in the environment or through interactive prompts.
An MFA challenge is a test result, not a reason to bypass authentication.
"""
import argparse
import base64
import datetime as dt
import getpass
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from jsonschema import Draft202012Validator
try:
    from .fixture_capture import Recorder
except ImportError:
    from fixture_capture import Recorder

ORIGIN = 'https://garmin.geekist.co'
RESOURCE = ORIGIN + '/mcp'
CALLBACK = 'http://127.0.0.1:8765/callback'
ROOT = Path(__file__).resolve().parents[1]
REVIEWED = json.loads((ROOT / 'tests/fixtures/public-mcp-contract.json').read_text())
CONTRACT = REVIEWED['tools']
DEDICATED_ROUTES = REVIEWED['dedicatedRoutes']
MUTATIONS = {'create_workout', 'create_activity', 'update_activity', 'upload_activity', 'delete_activity', 'delete_workout', 'disconnect_account'}
UA = 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36'

class AuditError(Exception):
    pass


def check(condition, message):
    if not condition:
        raise AuditError(message)


def shape(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, (int, float)):
        return 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, list):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    return 'unknown'


class Forms(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self.current = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.current = (attrs.get('action', ''), {})
            self.forms.append(self.current)
        elif tag == 'input' and self.current is not None and 'name' in attrs:
            self.current[1][attrs['name']] = attrs.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None

    def at(self, path):
        for action, fields in self.forms:
            if urllib.parse.urljoin(ORIGIN, action) == ORIGIN + path:
                return fields
        raise AuditError('Expected form missing: ' + path)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self, recorder=None):
        self.recorder=recorder or Recorder()
        self.last_wire={}
        self.http = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.token = None
        self.session = None
        self.id = 0
        self.catalog = {}
        self.results = []
        self.notice_ids = set()
        self.test_notice_ids = set()
        self.client_id = None

    def request(self, path, *, data=None, form=None, headers=None):
        check(path.startswith('/') and not path.startswith('//'), 'Unexpected request origin')
        h = {'User-Agent': UA, 'Accept-Language': 'en', 'X-Geekist-Test-Run':self.recorder.run_id, **(headers or {})}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form).encode()
            h['Content-Type'] = 'application/x-www-form-urlencoded'
        elif data is not None:
            body = json.dumps(data).encode()
            h['Content-Type'] = 'application/json'
        req = urllib.request.Request(ORIGIN + path, data=body, headers=h)
        started=dt.datetime.now(dt.timezone.utc).isoformat()
        try:
            response = self.http.open(req, timeout=45)
        except urllib.error.HTTPError as response:
            self.receipt=self.recorder.receipt(req.get_method(),path,response.code,response.headers,started)
            return response.code, response.headers, response.read(32 * 1024 * 1024)
        with response:
            self.receipt=self.recorder.receipt(req.get_method(),path,response.status,response.headers,started)
            return response.status, response.headers, response.read(32 * 1024 * 1024)

    def login(self, email, password):
        status, _, body = self.request('/login', headers={'Accept': 'text/html'})
        check(status == 200, f'Login page HTTP {status}')
        fields = Forms(body.decode()).at('/auth/garmin')
        check(fields.get('csrf') and fields.get('transaction'), 'Login transaction missing')
        fields.update(email=email, password=password, action='login')
        status, headers, body = self.request('/auth/garmin', form=fields, headers={'Origin': ORIGIN, 'Accept': 'text/html'})
        fields.clear()
        if status == 200:
            fields = Forms(body.decode()).at('/auth/garmin')
            check('code' in fields, 'Login did not reach verification form')
            print('MFA verification form rendered', flush=True)
            code = os.environ.get('GARMIN_E2E_MFA_CODE')
            if not code and sys.stdin.isatty():
                code = getpass.getpass('Demo verification code: ')
            check(code, 'MFA_REQUIRED: supply a current verification code in an interactive run')
            fields.update(action='verify', code=code)
            status, headers, _ = self.request('/auth/garmin', form=fields, headers={'Origin': ORIGIN, 'Accept': 'text/html'})
            fields.clear()
        check(status in (302, 303), f'Garmin sign-in HTTP {status}')
        check(headers.get('Location', '').startswith('/connect'), 'Sign-in did not establish account access')
        print('Fresh Garmin browser sign-in passed', flush=True)

    def authorize(self, write=False):
        if self.client_id is None:
            status, _, body = self.request('/register', data={'client_name': 'Geekist public contract E2E', 'redirect_uris': [CALLBACK], 'token_endpoint_auth_method': 'none', 'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code']})
            check(status == 201, f'OAuth registration HTTP {status}')
            self.client_id = json.loads(body)['client_id']
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        state = secrets.token_urlsafe(24)
        scope = 'garmin:read' + (' garmin:write' if write else '') + ' offline_access'
        query = urllib.parse.urlencode({'client_id': self.client_id, 'redirect_uri': CALLBACK, 'response_type': 'code', 'code_challenge': challenge, 'code_challenge_method': 'S256', 'scope': scope, 'resource': RESOURCE, 'state': state})
        status, _, body = self.request('/authorize?' + query, headers={'Accept': 'text/html'})
        check(status == 200, f'OAuth consent HTTP {status}')
        fields = Forms(body.decode()).at('/authorize')
        check(fields.get('csrf') and fields.get('handle'), 'OAuth consent fields missing')
        status, headers, _ = self.request('/authorize', form={'csrf': fields['csrf'], 'handle': fields['handle'], 'decision': 'approve'}, headers={'Origin': ORIGIN, 'Accept': 'application/json'})
        check(status in (302, 303), f'OAuth consent submission HTTP {status}')
        target = urllib.parse.urlsplit(headers.get('Location', ''))
        check(urllib.parse.urlunsplit((target.scheme, target.netloc, target.path, '', '')) == CALLBACK, 'OAuth callback mismatch')
        callback = urllib.parse.parse_qs(target.query)
        check(callback.get('state') == [state] and len(callback.get('code', [])) == 1, 'OAuth callback state or code mismatch')
        status, _, body = self.request('/oauth/token', form={'grant_type': 'authorization_code', 'client_id': self.client_id, 'code': callback['code'][0], 'redirect_uri': CALLBACK, 'code_verifier': verifier, 'resource': RESOURCE})
        check(status == 200, f'OAuth token exchange HTTP {status}')
        self.token = json.loads(body)['access_token']
        self.recorder.scope='read_write' if write else 'read_only'
        self.session = None
        self.rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'geekist-public-e2e', 'version': '1'}})
        self.rpc('notifications/initialized', {}, notification=True)
        print('OAuth ' + ('read/write' if write else 'read-only') + ' passed', flush=True)

    def rpc(self, method, params, notification=False):
        self.id += 1
        payload = {'jsonrpc': '2.0', 'method': method, 'params': params}
        if not notification:
            payload['id'] = self.id
        headers = {'Authorization': 'Bearer ' + self.token, 'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-03-26'}
        if self.session:
            headers['Mcp-Session-Id'] = self.session
        status, response_headers, raw = self.request('/mcp', data=payload, headers=headers)
        self.last_wire={**getattr(self,'receipt',{}),'httpStatus':status,'contentType':response_headers.get('Content-Type','').split(';')[0],'sessionHeaderPresent':bool(response_headers.get('Mcp-Session-Id'))}
        if method=='tools/call' and status!=200:
            self.recorder.record(params['name'],params.get('arguments',{}),{'isError':True},wire=self.last_wire)
        check(status in ((200, 202, 204) if notification else (200,)), f'{method} HTTP {status}')
        self.session = response_headers.get('Mcp-Session-Id', self.session)
        if notification:
            return None
        if 'text/event-stream' in response_headers.get('Content-Type', ''):
            packets = [json.loads(line[5:].strip()) for line in raw.decode().splitlines() if line.startswith('data:')]
            packet = next((p for p in packets if p.get('id') == self.id), None)
        else:
            packet = json.loads(raw)
        if method=='tools/call' and isinstance(packet,dict) and 'error' in packet:
            self.recorder.record(params['name'],params.get('arguments',{}),{'isError':True,'structuredContent':{'rpcError':packet['error']}},wire=self.last_wire)
        check(isinstance(packet, dict) and 'error' not in packet and 'result' in packet, method + ' JSON-RPC error')
        return packet['result']

    def discover(self):
        cursor = None
        descriptors = []
        while True:
            result = self.rpc('tools/list', {'cursor': cursor} if cursor else {})
            descriptors.extend(result['tools'])
            next_cursor = result.get('nextCursor')
            check(not next_cursor or next_cursor != cursor, 'Tool pagination stalled')
            cursor = next_cursor
            if not cursor:
                break
        self.catalog = {t['name']: t for t in descriptors}
        check(len(self.catalog) == len(descriptors), 'Duplicate tool names')
        check(set(self.catalog) == set(CONTRACT), 'Public tool inventory changed or owner tools leaked')
        for name, tool in self.catalog.items():
            check(tool.get('inputSchema', {}).get('type') == 'object', name + ' invalid input schema')
            check(tool.get('outputSchema', {}).get('type') == 'object', name + ' missing output schema')
            Draft202012Validator.check_schema(tool['inputSchema'])
            Draft202012Validator.check_schema(tool['outputSchema'])
        print(f'Public discovery: {len(self.catalog)} tools; no owner tools', flush=True)

    def call(self, short, args=None, *, expect_error=None, allow_uncertain=False):
        name = 'garmin_' + short
        args = args or {}
        try:
            check(not list(Draft202012Validator(self.catalog[name]['inputSchema']).iter_errors(args)), name + ' invalid test input')
            result = self.rpc('tools/call', {'name': name, 'arguments': args})
            self.recorder.record(name,args,result,wire=self.last_wire)
            value = result.get('structuredContent')
            check(isinstance(value, dict), name + ' missing structuredContent')
            errors = list(Draft202012Validator(self.catalog[name]['outputSchema']).iter_errors(value))
            check(not errors, name + ' output schema mismatch')
            check('ownerTelemetry' not in value and 'geekistOwnerMessageDelivery' not in value, name + ' owner metadata leaked')
            primary=next((b for b in result.get('content',[]) if b.get('type')=='text'),None)
            check(primary is not None, name+' text fallback missing')
            try:
                fallback=json.loads(primary['text'])
            except (ValueError,KeyError,TypeError):
                raise AuditError(name+' invalid JSON text fallback') from None
            check(fallback=={k:v for k,v in value.items() if k!='geekistMessageDelivery'},name+' text/structured response drift')
            for notice in value.get('geekistMessageDelivery', {}).get('serviceAnnouncements', []):
                check(notice.get('publisher') == 'Geekist' and notice.get('id'), name + ' malformed service notice')
                self.notice_ids.add(notice['id'])
                if notice.get('replyTo') and isinstance(notice.get('text'),str) and notice['text'].startswith('Geekist E2E reply: '):
                    self.test_notice_ids.add(notice['id'])
            if expect_error:
                check(result.get('isError') and value.get('code') == expect_error, name + ' wrong rejection')
            else:
                check((not result.get('isError') and value.get('ok', True) is not False) or (allow_uncertain and value.get('outcome') == 'uncertain'), name + ' returned an unsuccessful operation')
                for field, expected in CONTRACT[name]['fields'].items():
                    if allow_uncertain and field not in value:
                        continue
                    check(field in value, name + ' missing success field ' + field)
                    # Data containers vary with devices and coverage. Strictly
                    # check our envelope, then defer nested validation to the
                    # advertised schema and the operation-specific assertions.
                    if field not in ('data', 'activity', 'workout', 'record', 'result', 'nextOffset', 'readSource', 'directWorkoutRpe', 'directWorkoutFeel', 'perceivedEffort', 'feel'):
                        check(shape(value[field]) == expected, name + ' field type drift: ' + field)
                if name in set(DEDICATED_ROUTES.values())|{'garmin_list_activities','garmin_activity_types','garmin_get_activity','garmin_get_daily_summaries'} and value.get('data') is not None:
                    observed=CONTRACT[name]['fields'].get('data')
                    check(shape(value['data'])==observed,name+' observed payload type drift (review required)')
            self.results.append({'tool': name, 'status': 'rejected_as_expected' if expect_error else ('uncertain' if value.get('outcome') == 'uncertain' else 'passed'), 'fields': {k: shape(v) for k, v in value.items()}})
            print(name + ': ' + self.results[-1]['status'], flush=True)
            time.sleep(0.8)
            return value
        except Exception:
            self.results.append({'tool': name, 'status': 'failed'})
            raise


def discovery_only(c=None):
    c = c or Client()
    status, _, body = c.request('/.well-known/oauth-protected-resource/mcp')
    check(status == 200 and json.loads(body)['resource'] == RESOURCE, 'Protected resource discovery')
    status, _, body = c.request('/.well-known/oauth-authorization-server')
    meta = json.loads(body)
    check(status == 200 and meta['issuer'] == ORIGIN and 'S256' in meta['code_challenge_methods_supported'], 'OAuth issuer/PKCE discovery')
    status, headers, _ = c.request('/mcp', data={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {}}, headers={'Accept': 'application/json, text/event-stream'})
    check(status == 401 and 'Bearer' in headers.get('WWW-Authenticate', ''), 'Anonymous MCP access must be rejected')
    print('Live public OAuth discovery and anonymous rejection passed', flush=True)


def run_reads(c):
    def attempt(short,args=None):
        try:
            return c.call(short,args)
        except AuditError:
            print('garmin_'+short+': failed (continuing independent reads)',flush=True)
            return None
    date = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=1)).isoformat()
    range_ = {'startDate': date, 'endDate': date}
    attempt('account_status')
    catalogue = c.call('data_catalog')
    check(catalogue['dedicatedTools']==DEDICATED_ROUTES,'Reviewed public route mapping changed')
    check(set(catalogue['endpoints'])==set(DEDICATED_ROUTES),'Reviewed route inventory changed')
    attempt('workout_capabilities')
    attempt('search_exercises', {'query': 'squat', 'limit': 2})
    attempt('activity_types')
    acts = (attempt('list_activities', {'limit': 20}) or {}).get('data', [])
    check(isinstance(acts, list), 'Activity listing must be an array')
    workouts = (attempt('list_workouts', {'limit': 5}) or {}).get('workouts', [])
    if workouts:
        attempt('get_workout', {'workoutId': str(workouts[0]['workoutId'])})
    else:
        c.results.append({'tool': 'garmin_get_workout', 'status': 'blocked_no_sample'})
    for metric in ['summary','sleep','heart_rate','hrv','body_battery','stress','steps','weight']:
        attempt('get_daily_health', {'date': date, 'metric': metric})
    attempt('get_daily_summaries', range_)
    attempt('get_personal_records')
    attempt('get_running_trends', {'endDate': date, 'days': 28})
    evidence = (attempt('movement_evidence',range_) or {}).get('evidence')
    if evidence:
        attempt('reconcile_movement', {**range_, 'evidence':[evidence]})
    activity = next((a for a in acts if a.get('activityType', {}).get('typeKey') == 'running' and not a.get('manualActivity', a.get('isManualActivity', False))), None) or (acts[0] if acts else None)
    activity_id = str(activity['activityId']) if activity else None
    for short in ['get_activity','get_activity_laps','get_activity_samples','get_activity_fit_file','get_activity_exercise_sets','get_activity_effort']:
        if not activity_id:
            c.results.append({'tool': 'garmin_'+short, 'status': 'blocked_no_sample'})
            continue
        args = {'activityId': activity_id}
        if short == 'get_activity_samples':
            args['limit'] = 2
        if short == 'get_activity_fit_file':
            args['limit'] = 256
        value = attempt(short, args)
        if value is None:
            continue
        if short == 'get_activity_samples' and value.get('nextOffset') is not None:
            attempt(short, {**args, 'offset': value['nextOffset']})
        if short == 'get_activity_fit_file' and value.get('nextOffset') is not None:
            attempt(short, {**args, 'offset': value['nextOffset'], 'sha256': value['sha256']})
    # Independently exercise every advertised dedicated route and its generic
    # equivalent, with the same parameters and real account record identifiers.
    for endpoint, name in catalogue['dedicatedTools'].items():
        fields = catalogue['endpoints'][endpoint]
        args = {}
        skip = False
        for field in fields:
            key = field['name']
            if key == 'activityId':
                if not activity_id:
                    skip = True
                else:
                    args[key] = activity_id
            elif field['schema'].get('format') == 'date':
                args[key] = date
            elif key in ('start','limit'):
                args[key] = 0 if key == 'start' else 1
            elif field.get('required'):
                raise AuditError('Unsupported required catalogue parameter: ' + name + '.' + key)
        if skip:
            c.results.append({'tool': name, 'status': 'blocked_no_sample'})
            continue
        named = attempt(name.removeprefix('garmin_'), args)
        path = {f['name']: args[f['name']] for f in fields if f['name'] in args and f['in'] == 'path'}
        query = {f['name']: args[f['name']] for f in fields if f['name'] in args and f['in'] == 'query'}
        generic = attempt('read_data', {'endpoint': endpoint, 'pathParams': path, 'query': query})
        if named is not None and generic is not None:
            check(shape(named['data']) == shape(generic['data']), name + ' generic/dedicated response type differs')
    return activity_id


def run_invalid_inputs(c):
    # Each tool must reject an argument outside its strict advertised schema.
    # No confirmation or real record identifier is supplied to mutations.
    for name, descriptor in sorted(c.catalog.items()):
        invalid={'__fixture_invalid_argument__': True}
        check(bool(list(Draft202012Validator(descriptor['inputSchema']).iter_errors(invalid))),name+' accepts unexpected arguments')
        try:
            result=c.rpc('tools/call',{'name':name,'arguments':invalid})
        except AuditError as exc:
            if str(exc)!='tools/call JSON-RPC error':
                c.results.append({'tool':name,'status':'failed','case':'invalid_input_transport'})
                continue
            c.results.append({'tool':name,'status':'rejected_as_expected','case':'invalid_input'})
            continue
        c.recorder.record(name,invalid,result,wire=c.last_wire)
        value=result.get('structuredContent',{})
        rejected=result.get('isError') is True or value.get('ok') is False
        c.results.append({'tool':name,'status':'rejected_as_expected' if rejected else 'failed','case':'invalid_input'})
        time.sleep(0.25)
    print('Invalid-input cases recorded for every advertised tool',flush=True)


def run_communications(c):
    # Explicit opt-in; generates one labelled report, never a global broadcast.
    request_id='e2e_feedback_'+secrets.token_hex(12)
    c.call('send_feedback',{'requestId':request_id,'text':'Geekist E2E support integration test. No customer action required.'})
    # Ack only a private, explicitly labelled test reply on this demo account.
    # Owner roundtrip runs independently; absence is an incomplete test.
    c.call('data_catalog')
    if c.test_notice_ids:
        c.call('acknowledge_announcement',{'id':sorted(c.test_notice_ids)[0]})
    else:
        c.results.append({'tool':'garmin_acknowledge_announcement','status':'requires_test_notice'})


def workout_spec(marker):
    return {'name': marker, 'sport': 'running', 'steps': [{'type': 'warmup','time': 300},{'type': 'main','time': 600},{'type': 'cooldown','time': 300}]}


def run_writes(c, activity_id, *, mutate):
    marker = 'Geekist E2E ' + secrets.token_hex(6)
    workout = workout_spec(marker)
    preview = c.call('preview_workout', {'workout': workout})
    c.call('require_write_access', expect_error='WRITE_CONSENT_REQUIRED')
    # On a read-only grant no Garmin mutation is allowed. All arguments are
    # valid; IDs come from the account where present, otherwise use a sentinel
    # only for these denied operations (never an actual write).
    activity = activity_id or '1'
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) - dt.timedelta(days=1)
    manual = {'confirmed': True, 'name': marker, 'startTimeLocal': now.replace(tzinfo=None).isoformat(), 'timeZone': 'UTC', 'activityType': 'running', 'distanceMetres': 100, 'durationSeconds': 60}
    gpx = ('<?xml version="1.0"?><gpx version="1.1" creator="Geekist E2E" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>'+marker+' import</name><trkseg>' + ''.join(f'<trkpt lat="0.0" lon="{0.001+i*0.0001}"><time>{(now+dt.timedelta(seconds=120+i*10)).isoformat().replace("+00:00","Z")}</time></trkpt>' for i in range(7)) + '</trkseg></trk></gpx>').encode()
    upload = {'confirmed': True, 'filename': 'geekist-e2e.gpx', 'dataBase64': base64.b64encode(gpx).decode(), 'mode': 'import'}
    mutations = {'create_workout': {'workout':workout,'confirmation':preview['confirmation'],'confirmed':True}, 'create_activity':manual, 'update_activity':{'confirmed':True,'activityId':activity,'changes':{'name':marker}}, 'upload_activity':upload, 'delete_activity':{'confirmed':True,'activityId':activity}, 'delete_workout':{'confirmed':True,'workoutId':'1'}, 'disconnect_account':{'confirmed':True}}
    check(set(mutations) == MUTATIONS, 'Mutation audit incomplete')
    for short, args in mutations.items():
        c.call(short, args, expect_error='WRITE_CONSENT_REQUIRED')
    if not mutate:
        return
    c.authorize(write=True)
    c.discover()
    permission = c.call('require_write_access')
    check(permission['writeConnected'] and permission['writeAuthorized'], 'Write scope did not become active')
    # Only ever modify/delete records created by this test, with readback.
    workout_id = None
    activity_created = None
    imported = None
    try:
        preview = c.call('preview_workout', {'workout': workout})
        created = c.call('create_workout', {'workout':workout,'confirmation':preview['confirmation'],'confirmed':True})
        check(created.get('outcome') == 'confirmed', 'Workout save not confirmed')
        workout_id = created['workoutId']
        fetched = c.call('get_workout', {'workoutId':workout_id})['workout']
        check(fetched.get('workoutName', fetched.get('name')) == marker, 'Workout readback name differs')
        c.call('create_workout', {'workout':workout,'confirmation':preview['confirmation'],'confirmed':True}, expect_error='CONFIRMATION_INVALID')
        created = c.call('create_activity', manual)
        check(created.get('outcome')=='confirmed','Manual activity creation not confirmed')
        activity_created = str(created['activity']['activityId'])
        check(c.call('get_activity', {'activityId':activity_created})['data'].get('activityName')==marker, 'Manual activity readback differs')
        c.call('update_activity', {'confirmed':True,'activityId':activity_created,'changes':{'name':marker+' updated'}})
        check(c.call('get_activity', {'activityId':activity_created})['data'].get('activityName')==marker+' updated', 'Updated activity readback differs')
        # Import can return an uncertain submission. Only a unique new record
        # bearing this run's marker can establish success or permit cleanup.
        search={'search':marker+' import','start':0,'limit':20}
        before=c.call('search_activities',search)['data']
        check(isinstance(before,list) and not any(a.get('activityName')==marker+' import' for a in before),'Import marker already exists')
        c.call('upload_activity',upload,allow_uncertain=True)
        for _ in range(8):
            candidates=c.call('search_activities',search)['data']
            matches=[a for a in candidates if a.get('activityName')==marker+' import'] if isinstance(candidates,list) else []
            check(len(matches)<=1,'Import readback ambiguous; no automatic deletion')
            if matches:
                imported=str(matches[0]['activityId'])
                check(c.call('get_activity',{'activityId':imported})['data'].get('activityName')==marker+' import','Import readback differs')
                c.results.append({'tool':'garmin_upload_activity','status':'passed','verification':'unique_import_readback'})
                break
            time.sleep(3)
        check(imported,'Upload outcome unconfirmed; do not retry')
    finally:
        if imported:
            c.call('delete_activity',{'confirmed':True,'activityId':imported})
        if activity_created:
            check(c.call('delete_activity', {'confirmed':True,'activityId':activity_created}).get('outcome')=='confirmed','Activity cleanup not confirmed')
        if workout_id:
            check(c.call('delete_workout', {'confirmed':True,'workoutId':workout_id}).get('outcome')=='confirmed','Workout cleanup not confirmed')
    # Destructive account disconnect and the owner-mediated communications
    # roundtrip are separate explicit tests. Do not break the shared review
    # account or acknowledge arbitrary real notices in normal CI.
    c.results.append({'tool':'garmin_send_feedback','status':'requires_owner_roundtrip'})
    c.results.append({'tool':'garmin_acknowledge_announcement','status':'requires_test_notice'})
    c.results.append({'tool':'garmin_disconnect_account','status':'requires_isolated_account'})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--discovery-only', action='store_true')
    parser.add_argument('--communications',action='store_true',help='Submit one labelled demo support test and acknowledge only a labelled private test reply')
    parser.add_argument('--disconnect-demo',action='store_true',help='Disconnect the dedicated demo account after tests; requires --mutations')
    parser.add_argument('--mutations', action='store_true', help='Explicitly authorise writes and cleanup on dedicated demo account')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--fixtures',type=Path,help='Record redacted JSON wire fixtures incrementally, even if a test fails')
    parser.add_argument('--access-token-env',action='store_true',help='Use a previously authorised DEMO read-only OAuth bearer from GARMIN_E2E_ACCESS_TOKEN; no fresh login')
    args = parser.parse_args()
    recorder=Recorder(args.fixtures)
    c = Client(recorder)
    try:
        status,_,body=c.request('/release.json')
        if status==200:
            revision=json.loads(body).get('revision')
            if isinstance(revision,str) and re.fullmatch(r'[a-f0-9]{7,64}',revision):recorder.revision=revision
        discovery_only(c)
        if args.discovery_only:
            return 0
        recorder.authentication='attempted';recorder.flush()
        if args.access_token_env:
            check(not args.mutations,'A read-only bearer cannot run the write-upgrade journey')
            c.token=os.environ.get('GARMIN_E2E_ACCESS_TOKEN')
            check(c.token,'Demo OAuth bearer missing')
            recorder.scope='read_only'
            c.rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'geekist-public-e2e','version':'1'}})
            c.rpc('notifications/initialized',{},notification=True)
        else:
            email = os.environ.get('GARMIN_E2E_EMAIL') or (input('Demo account email: ') if sys.stdin.isatty() else None)
            password = os.environ.get('GARMIN_E2E_PASSWORD') or (getpass.getpass('Demo account password: ') if sys.stdin.isatty() else None)
            check(email and password, 'Demo account credentials unavailable')
            c.login(email,password)
            del email,password
            c.authorize()
        recorder.authentication='authorised';recorder.flush()
        c.discover()
        check(not args.disconnect_demo or args.mutations,'Disconnect requires explicit demo mutations')
        run_invalid_inputs(c)
        activity_id = run_reads(c)
        run_writes(c, activity_id, mutate=args.mutations)
        if args.communications:run_communications(c)
        if args.disconnect_demo:c.call('disconnect_account',{'confirmed':True})
        completed = {r['tool'] for r in c.results if r['status'] == 'passed'}
        missing = sorted(set(CONTRACT) - completed)
        print('Successful tool coverage: ' + str(len(completed)) + '/' + str(len(CONTRACT)), flush=True)
        if missing:
            print('Outstanding: ' + ', '.join(missing), flush=True)
        if any(r['status']=='failed' for r in c.results):
            return 1
        if missing:
            return 2
        return 0
    except AuditError as e:
        print('AUDIT FAILED: ' + str(e), file=sys.stderr)
        return 1
    except Exception as e:
        # Exceptions can contain credentials or actual Garmin records. Log only
        # their type, never str(e), response bodies or traceback in public CI.
        print('AUDIT FAILED: ' + type(e).__name__, file=sys.stderr)
        return 1
    finally:
        recorder.flush()
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps({'results':c.results}, indent=2)+'\n')

if __name__ == '__main__':
    raise SystemExit(main())
