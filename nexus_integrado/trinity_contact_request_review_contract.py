"""Conservative *offline* shape audit for the NEXUS fictitious self-booking pilot.

This does NOT authenticate Meta ingress, verify a server-held request/offer,
resolve patient identity, prove consent, or authorize booking/Google WRITE.
Caller-supplied packets can be fabricated and may all agree falsely.
"""

_REQUEST = frozenset({"clinic_id", "channel_ref", "contact_ref", "request_ref",
                      "patient_ref", "patient_state", "acting_for", "operation"})
_OFFER = frozenset({"clinic_id", "channel_ref", "contact_ref", "request_ref",
                    "patient_ref", "offer_ref", "service_ref", "slot_ref"})
_CONFIRM = frozenset({"clinic_id", "channel_ref", "contact_ref", "request_ref",
                      "patient_ref", "offer_ref", "inbound_event_ref",
                      "source_message_ref", "patient_action"})
_BINDING = ("clinic_id", "channel_ref", "contact_ref", "request_ref", "patient_ref")


def _shape(packet, keys, kind):
    if type(packet) is not dict or packet.keys() != keys:
        raise ValueError(f"{kind}: unexpected or missing fields")
    for value in packet.values():
        if (type(value) is not str or not 1 <= len(value) <= 250
                or any(ord(c) < 33 or ord(c) > 126 for c in value)):
            raise ValueError(f"{kind}: invalid value")


def check_pilot_contact_request_packet(*, request, offer, confirmation):
    """Reject inconsistent synthetic documents; success is NEVER authorization.

    The ingress, offer and request MUST each come from independently trusted
    stores in production; this function does not check that precondition.
    """
    _shape(request, _REQUEST, "request")
    _shape(offer, _OFFER, "offer")
    _shape(confirmation, _CONFIRM, "confirmation")
    if (request["operation"] != "create" or request["acting_for"] != "self"
            or request["patient_state"] != "unverified_prospective"):
        raise ValueError("pilot does not authorize proxy or existing patient identity")
    if (confirmation["patient_action"] != "explicit_confirm"
            or confirmation["offer_ref"] != offer["offer_ref"]):
        raise ValueError("no offer-bound explicit confirmation")
    for field in _BINDING:
        if offer[field] != request[field] or confirmation[field] != request[field]:
            raise ValueError(f"contact/request binding differs: {field}")
    # Keep different identifiers for contact, request, prospective patient, offer.
    if len({request["contact_ref"], request["request_ref"],
            request["patient_ref"], offer["offer_ref"]}) != 4:
        raise ValueError("contact, request, patient and offer must not be aliases")
    if confirmation["inbound_event_ref"] == confirmation["source_message_ref"]:
        raise ValueError("transport event and message references must be distinct")
    return None
