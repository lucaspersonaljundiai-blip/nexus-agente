"""Planning only: exact stage/asset reconciliation, never provider authority.

No reviewed speech exists in this manifest. Do not turn a candidate into a send
by treating a successful lookup as approval. Live integration remains pending.
"""
from dataclasses import dataclass


# Number, stage, reconciliation decision. Changes to recordings require new
# hashes and listening review; do not relabel old bytes as replacement speech.
CLIPS = (
    (1, 'welcome', 'review'),
    (2, 'motive', 'replace'),
    (3, 'visit', 'review'),
    (4, 'exams', 'replace'),
    (5, 'availability_lookup', 'review'),
    (6, 'slot_choice', 'replace'),
    (7, 'summary_confirmation', 'replace'),
    (8, 'professional_pending', 'other_scenario'),
    (9, 'booking_confirmed', 'replace'),
    (10, 'reschedule_request', 'other_scenario'),
    (11, 'reschedule_confirmation', 'other_scenario'),
    (12, 'reschedule_done', 'other_scenario'),
    (13, 'cancel_confirmation', 'other_scenario'),
    (14, 'cancel_done', 'other_scenario'),
    (15, 'slot_conflict', 'review'),
    (16, 'clarification', 'review'),
    (17, 'human_handoff', 'other_scenario'),
    (18, 'stop_ack', 'blocked_stop_audio'),
    (19, 'booking_uncertain', 'other_scenario'),
    (20, 'no_slots', 'review'),
    (21, 'waitlist_offer', 'other_scenario'),
    (22, 'waitlist_joined', 'other_scenario'),
    (23, 'waitlist_vacancy', 'other_scenario'),
    (24, 'reminder', 'other_scenario'),
    (25, 'offer_expired', 'review'),
    (26, 'professional_refusal', 'other_scenario'),
    (27, 'text_only', 'text_only'),
    (28, 'audio_opt_in', 'review'),
    (29, 'correction', 'other_scenario'),
    (30, 'conversation_end', 'review'),
)


@dataclass(frozen=True)
class AudioPlan:
    status: str
    candidate_number: int | None = None
    # A plan never approves media, even for a semantically matching candidate.
    send_allowed: bool = False


def plan_audio(stage, *, audio_preference=False, stopped=False):
    """Match exactly; missing stage is not approximated by another recording.

    The trusted host must read preference/STOP from committed state. These
    inputs are not patient-provided permissions. No fallback to welcome audio.
    """
    if type(stage) is not str or type(audio_preference) is not bool or type(stopped) is not bool:
        raise ValueError('Typed committed conversation state required')
    if stopped:
        return AudioPlan('STOPPED')
    if not audio_preference:
        return AudioPlan('TEXT_ONLY')
    if stage == 'exam_kind':
        return AudioPlan('MISSING_RECORDING')
    row = next((row for row in CLIPS if row[1] == stage), None)
    if row is None:
        return AudioPlan('UNKNOWN_STAGE')
    number, _, decision = row
    statuses = {
        'review': 'LISTENING_REVIEW_REQUIRED',
        'replace': 'REPLACEMENT_REQUIRED',
        'other_scenario': 'OUTSIDE_SOLO_PATH',
        'blocked_stop_audio': 'STOP_AUDIO_DISABLED',
        'text_only': 'TEXT_ONLY',
    }
    return AudioPlan(statuses[decision], number)
