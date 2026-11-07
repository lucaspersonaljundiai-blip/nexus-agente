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
        # A dict's flags are self-asserted and do not prove trusted provenance.
        # Never forward a caller-supplied menu across the AI boundary.
        return {"kind": "handoff", "status": result.status,
                "text": result.text, "send_performed": False,
                "booking_performed": False}
    return {"kind": "text_draft", "status": result.status, "text": result.text,
            "send_performed": False, "booking_performed": False}
