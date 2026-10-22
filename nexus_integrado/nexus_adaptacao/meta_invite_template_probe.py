"""Read-only Meta message-template lookup for the FAMILY INVITATION.

Called only under an explicit one-time laboratory startup toggle.
Checks Meta's WABA message template statuses; does NOT create/send a template,
make a WhatsApp message, log credentials or expose customer data.
"""
from __future__ import annotations
import json
import re
import urllib.error
import urllib.parse
import urllib.request

_WABA_ID="3490306064464716"
_NAME="nexus_convite_piloto_familiar"
_V=re.compile(r"v[0-9]{1,2}\.[0-9]{1,2}\Z")

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def check_templates(env: dict) -> dict:
    if env.get("NEXUS_META_INVITE_TEMPLATE_PROBE")!="1":
        raise PermissionError("Template probe not enabled")
    token=env.get("NEXUS_META_ACCESS_TOKEN","")
    version=env.get("NEXUS_META_GRAPH_VERSION","")
    if (not isinstance(token,str) or len(token)<32 or
        any(x.isspace() for x in token) or not _V.fullmatch(version)):
        raise ValueError("Meta template preflight incomplete")
    url=("https://graph.facebook.com/"+version+"/"+_WABA_ID+
         "/message_templates?fields=name%2Clanguage%2Cstatus&limit=100")
    request=urllib.request.Request(url,method="GET",headers={
        "Authorization":"Bearer "+token,"Accept":"application/json"})
    with urllib.request.build_opener(_NoRedirect).open(request,timeout=10) as res:
        if res.status!=200:
            raise RuntimeError("Meta template listing unavailable")
        raw=res.read(32769)
        if len(raw)>32768:
            raise ValueError("Listing unexpectedly large")
        document=json.loads(raw)
    items=document.get("data",[])
    if not isinstance(items,list):
        raise ValueError("Template listing malformed")
    matches=[x for x in items if isinstance(x,dict) and
             x.get("name") in (_NAME,"hello_world")]
    return {
        "queried_meta":True,
        "invite_name":_NAME,
        "specific_invite_approved":any(
            x.get("name")==_NAME and x.get("language")=="pt_BR"
            and x.get("status")=="APPROVED" for x in matches),
        "invite_template_exists":any(x.get("name")==_NAME for x in matches),
        "hello_world_template_exists":any(x.get("name")=="hello_world" for x in matches),
        "template_count_checked":len(items),
        "more_pages_not_checked":bool(document.get("paging",{}).get("next")),
        "no_messages_sent":True,
        "no_template_created":True,
    }
