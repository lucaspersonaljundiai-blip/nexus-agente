"""Isolated bridge: NIA draft routing + existing NEXUS menu planner, no I/O."""
from nia_offline_router import route_text

def prepare_pilot_response(message, *, adapter=None, consent=False, synthetic_only=True,
                           authorized_menu=None):
    """Caller must supply a menu built by the trusted NEXUS planner, never by AI."""
    result = route_text(message, adapter=adapter, consent=consent,
                        synthetic_only=synthetic_only)
    if result.requires_authorized_workflow:
        if authorized_menu is None:
            return {"kind": "handoff", "status": result.status,
                    "text": result.text, "send_performed": False,
                    "booking_performed": False}
        if not isinstance(authorized_menu, dict) or authorized_menu.get("does_not_confirm") is not True or authorized_menu.get("booking_performed") is not False or authorized_menu.get("send_performed") is not False or authorized_menu.get("kind") not in ("button", "list"):
            raise ValueError("Untrusted menu contract")
        return {"kind": "authorized_menu_draft", "status": result.status,
                "menu": dict(authorized_menu), "send_performed": False,
                "booking_performed": False}
    return {"kind": "text_draft", "status": result.status, "text": result.text,
            "send_performed": False, "booking_performed": False}
