"""V7 step-by-step conversation; pure transitions, no provider authority."""
from dataclasses import dataclass, replace
from .v6_intake_sequence import QUESTIONS

WELCOME = ('Olá! Eu sou a NIA, assistente virtual. Vamos fazer um agendamento '
           'de teste, com informações fictícias. Vou te fazer uma pergunta por vez.')
WELCOME_V8 = WELCOME + ' A consulta depende da aprovação do médico.'


@dataclass(frozen=True)
class Conversation:
    stage: str = 'welcome'
    phase: str = 'image'
    revision: int = 0
    audio_enabled: bool = True
    prompt_revision: int | None = None
    deferred_choice: str | None = None
    answers: tuple = ()
    medical_review_required: bool = False

    @property
    def ready(self):
        return self.stage == 'ready'


@dataclass(frozen=True)
class Message:
    stage: str
    kind: str
    revision: int
    text: str = ''


def pending(state):
    if state.stage in ('ready', 'held', 'stopped', 'human') or state.phase == 'waiting':
        return None
    if state.stage == 'welcome':
        if state.phase not in ('image', 'text', 'audio'):
            raise ValueError('Unknown welcome phase')
        greeting = WELCOME_V8 if state.medical_review_required else WELCOME
        return Message('welcome', state.phase, state.revision,
                       greeting if state.phase == 'text' else '')
    if state.stage not in QUESTIONS or state.phase not in ('text', 'audio'):
        raise ValueError('Unknown question phase')
    return Message(state.stage, state.phase, state.revision,
                   QUESTIONS[state.stage][0] if state.phase == 'text' else '')


def _advance(state, choice):
    options = QUESTIONS[state.stage][1]
    value = options[int(choice) - 1]
    stage = {'motive': 'visit', 'visit': 'exams',
             'exams': 'exam_kind' if value == 'sim' else 'ready',
             'exam_kind': 'ready'}[state.stage]
    return replace(state, stage=stage, phase='text', revision=state.revision + 1,
                   prompt_revision=None, deferred_choice=None,
                   answers=state.answers + ((state.stage, value),))


def acknowledge(state, *, revision, outcome):
    if type(revision) is not int or revision != state.revision or pending(state) is None:
        return state
    if outcome != 'accepted':
        return replace(state, stage='held', phase='text', revision=state.revision + 1,
                       deferred_choice=None)
    if state.stage == 'welcome':
        if state.phase == 'image':
            return replace(state, phase='text', revision=state.revision + 1)
        if state.phase == 'text' and state.audio_enabled:
            return replace(state, phase='audio', revision=state.revision + 1)
        return replace(state, stage='motive', phase='text', revision=state.revision + 1)
    if state.phase == 'text':
        return replace(state, phase='audio' if state.audio_enabled else 'waiting',
                       prompt_revision=state.revision, revision=state.revision + 1)
    if state.deferred_choice is not None:
        return _advance(state, state.deferred_choice)
    return replace(state, phase='waiting', revision=state.revision + 1)


def answer(state, *, prompt_revision, choice):
    # A fast response may arrive while the matching question's audio is pending.
    # Retain the first valid choice; never let the next question overtake audio.
    if (type(prompt_revision) is not int or prompt_revision != state.prompt_revision
            or state.stage not in QUESTIONS or state.phase not in ('audio', 'waiting')
            or type(choice) is not str or state.deferred_choice is not None
            or choice not in tuple(str(i + 1) for i in range(len(QUESTIONS[state.stage][1])))):
        return state
    if state.phase == 'audio':
        return replace(state, deferred_choice=choice)
    return _advance(state, choice)


def stop(state, *, human=False):
    return replace(state, stage='human' if human else 'stopped', phase='text',
                   revision=state.revision + 1, prompt_revision=None, deferred_choice=None)


def to_dict(state):
    from dataclasses import asdict
    data = asdict(state)
    if not state.medical_review_required:
        del data['medical_review_required']
    return data


def from_dict(data):
    fields = set(Conversation.__dataclass_fields__)
    if type(data) is not dict or set(data) not in (fields, fields - {'medical_review_required'}):
        raise ValueError('Invalid persisted conversation')
    data = dict(data)
    data['answers'] = tuple(tuple(row) for row in data['answers'])
    state = Conversation(**data)
    if (type(state.revision) is not int or state.revision < 0
            or type(state.audio_enabled) is not bool
            or type(state.medical_review_required) is not bool
            or state.prompt_revision is not None and (
                type(state.prompt_revision) is not int or state.prompt_revision < 0)
            or any(len(row) != 2 or row[0] not in QUESTIONS
                   or row[1] not in QUESTIONS[row[0]][1] for row in state.answers)):
        raise ValueError('Invalid persisted conversation')
    pending(state)
    return state
