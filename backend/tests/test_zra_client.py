"""ZRA transport, cross-process token reuse and refusal messages against Node."""
import json

import httpx
import pytest

from applications import zra
from tests import golden
from .test_application_helpers import node

MODULE = "test_zra_client"

CONFIG = {"baseUrl": "https://zra.parity.test", "apiKey": "fixture-key", "username": "fixture-user", "password": "fixture-password", "timeoutSeconds": 5}
TOKEN = {"header": {"status": "SUCCESS"}, "data": {"accessToken": "access", "refreshToken": "refresh", "tokenType": "Bearer", "expiresIn": 120, "refreshExpiresIn": 3600}}


SCRIPT = r"""
import {createZraClient} from './api/_lib/zra/client.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);process.env.LOS_SECRETS_KEY='fixture-only';let clock=1000000;const calls=[],store=new Map(),locks=new Map();
const tokenStore={get:async k=>store.get(k),set:async(k,v)=>{store.set(k,v);return 'OK'}};
const kvStore={set:async(k,v)=>{if(x.mode==='busy')return null;locks.set(k,v);return 'OK'},get:async k=>locks.get(k),del:async k=>locks.delete(k)};
const fetchImpl=async(url,o)=>{calls.push({url:String(url),method:o.method,headers:o.headers,...(o.body?{body:JSON.parse(o.body)}:{})});const auth=String(url).includes('/auth/');return new Response(JSON.stringify(auth?x.token:x.answer),{status:auth?x.status:200,headers:{'content-type':'application/json'}})};
const create=()=>createZraClient({config:x.config,fetchImpl,now:()=>clock,kvStore,tokenStore,encrypt:v=>'encrypted:'+v,decrypt:v=>v.slice(10),requestGate:async()=>{}});
const realSetTimeout=globalThis.setTimeout;globalThis.setTimeout=(cb)=>{clock+=100;queueMicrotask(cb);return 1};
let result;try{let client=create();await client.authenticate();if(x.mode==='reuse'){await create().authenticate();clock+=61000;await create().authenticate();result=await create().lookup('NRC',' 123456/10/1 ')}else if(x.mode==='lookup')result=await client.lookup('NRC','123456/10/1');else result={authenticated:true}}catch(e){result={message:e.message,code:e.code}}finally{globalThis.setTimeout=realSetTimeout}
console.log(JSON.stringify({result,calls,stored:[...store.entries()].map(([key,value])=>({key,value:JSON.parse(value.slice(10))}))}));
"""


@pytest.mark.parametrize("mode,status,token,answer", [
    ("reuse", 200, TOKEN, {"header": {"status": "SUCCESS"}, "data": {"tpin": " 123 ", "name": " Fixture Applicant ", "idNumber": "123456/10/1"}}),
    ("lookup", 200, TOKEN, {"header": {"errorCode": 5000}}),
    ("lookup", 200, TOKEN, {"header": {"status": "SUCCESS"}, "data": {"tpin": "123"}}),
    ("auth", 403, TOKEN, None), ("auth", 429, TOKEN, None), ("auth", 503, TOKEN, None),
    ("auth", 200, {"header": {"status": "FAILED"}}, None),
    ("auth", 200, {**TOKEN, "data": {**TOKEN["data"], "tokenType": "Basic"}}, None),
    ("auth", 200, {**TOKEN, "data": {**TOKEN["data"], "expiresIn": 0}}, None),
    ("auth", 200, {**TOKEN, "data": {**TOKEN["data"], "refreshToken": "bad\ntoken"}}, None),
    ("busy", 200, TOKEN, None),
])
def test_client_messages_requests_and_shared_tokens_match_node(request, monkeypatch, mode, status, token, answer):
    payload = {"mode": mode, "status": status, "token": token, "answer": answer, "config": CONFIG}
    # The case is the parametrize id; the recorded input is checked against the payload too.
    found = golden.expectations(MODULE, request.node.callspec.id, payload, lambda: node(SCRIPT, payload))
    monkeypatch.setenv("LOS_SECRETS_KEY", "fixture-only")
    clock, calls, stored, locks = [1000000], [], {}, {}
    class Store:
        def get(self, key):
            return stored.get(key)
        def set(self, key, value):
            stored[key] = value
    class Kv:
        def set(self, key, value, **kwargs):
            assert kwargs == {"nx": True, "ex": 60}
            if mode == "busy":
                return None
            locks[key] = value
            return "OK"
        def get(self, key):
            return locks.get(key)
        def delete(self, key):
            locks.pop(key, None)
    def fetch(url, **kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["timeout_ms"] == 5000
        calls.append({"url": url, "method": kwargs["method"], "headers": kwargs["headers"], **({"body": json.loads(kwargs["data"])} if kwargs.get("data") else {})})
        auth = "/auth/" in url
        return httpx.Response(status if auth else 200, json=token if auth else answer)
    def sleep(ms):
        clock[0] += ms
    def create():
        return zra.ZraClient(CONFIG, kv_store=Kv(), token_store=Store(), now=lambda: clock[0], sleep=sleep, fetch_impl=fetch, encrypt=lambda v: "encrypted:" + v, decrypt=lambda v: v[10:], request_gate=lambda: None)
    try:
        client = create()
        client.authenticate()
        if mode == "reuse":
            create().authenticate()
            clock[0] += 61000
            create().authenticate()
            result = create().lookup("NRC", " 123456/10/1 ")
        elif mode == "lookup":
            result = client.lookup("NRC", "123456/10/1")
        else:
            result = {"authenticated": True}
    except zra.ZraError as error:
        result = {"message": str(error), "code": error.code}
    actual = {"result": result, "calls": calls, "stored": [{"key": key, "value": json.loads(value[10:])} for key, value in stored.items()]}
    for source, _, expected in found:
        assert actual == expected, source


def test_gate_timeout_and_failed_store_prevent_network_calls(monkeypatch):
    monkeypatch.setenv("LOS_SECRETS_KEY", "fixture-only")
    clock, calls = [0], []
    class Unavailable:
        def set(self, *args, **kwargs):
            raise OSError("unavailable")
    client = zra.ZraClient(CONFIG, kv_store=Unavailable(), now=lambda: clock[0], fetch_impl=lambda *a, **k: calls.append(a))
    with pytest.raises(zra.ZraError) as failure:
        client.acquire_slot()
    assert failure.value.code == "zra_rate_gate_failed" and calls == []
    class Busy:
        def set(self, *args, **kwargs):
            return None
    client.kv = Busy()
    client.sleep = lambda ms: clock.__setitem__(0, clock[0] + ms)
    with pytest.raises(zra.ZraError) as failure:
        client.acquire_slot()
    assert failure.value.code == "zra_rate_limited" and calls == []
