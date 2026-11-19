"""V7 step-by-step conversation; pure transitions, no provider authority."""
from dataclasses import dataclass, field, replace
import re
from .v6_intake_sequence import QUESTIONS

WELCOME = ('Olá! Eu sou a NIA, assistente virtual. Vamos fazer um agendamento '
           'de teste, com informações fictícias. Vou te fazer uma pergunta por vez.')
APPROVAL_NOTICE = 'Sua consulta só será confirmada depois que o profissional aceitar o pedido.'
WELCOME_V8 = WELCOME + ' ' + APPROVAL_NOTICE
MODE_PROMPT = 'Você prefere ser atendido por voz ou por texto?'
LEGACY_MODE_PROMPT = APPROVAL_NOTICE + ' ' + MODE_PROMPT
SPOKEN_MODE_PROMPT = MODE_PROMPT + ' Se quiser responder em áudio, diga por voz ou por texto.'
WELCOME_V8_AUDIO = ('Olá! Eu sou a NIA, assistente virtual da clínica. '
                    + SPOKEN_MODE_PROMPT + ' Este é um agendamento de teste. ' + APPROVAL_NOTICE)
VOICE_RETRY = 'Não consegui entender seu áudio. Pode tentar de novo ou tocar numa das opções.'
QUESTION_LABELS = {'motive':('Avaliação','Limpeza','Revisão'),
                   'visit':('Primeira consulta','Retorno'),
                   'exams':('Sim','Não','Não sei'),
                   'exam_kind':('Radiografia','Tomografia','Outro'),
                   'mode':('Por voz','Por texto')}
REVIEW_LABELS = ('Confirmar', 'Corrigir')
EXAM_ANSWERS = ('Você informou que vai apresentar exames.',
                'Você informou que não vai apresentar exames.',
                'Você informou que ainda não sabe se vai apresentar exames.')


def prompt_labels(stage):
    if stage.startswith('review_') and stage[7:] in QUESTIONS:
        return REVIEW_LABELS
    return QUESTION_LABELS.get(stage, ())


def review_text(stage, choice):
    question = stage[7:]
    labels = prompt_labels(question)
    if not stage.startswith('review_') or not labels or choice not in tuple(
            str(index) for index in range(1, len(labels)+1)):
        raise ValueError('Exact review answer required')
    index = int(choice)-1
    selection = (EXAM_ANSWERS[index] if question == 'exams'
                 else f'Você escolheu {labels[index].lower()}.')
    return selection + ' Confirme ou corrija a sua resposta.'


@dataclass(frozen=True)
class VoiceReply:
    event_digest: str = field(repr=False)
    media_id: str = field(repr=False)
    media_sha256: str = field(repr=False)
    prompt_revision: int

    def __post_init__(self):
        if (not re.fullmatch(r'[0-9a-f]{64}', self.event_digest)
                or not re.fullmatch(r'[0-9]{5,40}', self.media_id)
                or not re.fullmatch(r'[A-Fa-f0-9]{64}|[A-Za-z0-9+/]{43}=', self.media_sha256)
                or type(self.prompt_revision) is not int or self.prompt_revision < 0):
            raise ValueError('Invalid voice reply')


@dataclass(frozen=True)
class Conversation:
    stage: str = 'welcome'
    phase: str = 'image'
    revision: int = 0
    audio_enabled: bool = True
    prompt_revision: int | None = None
    deferred_choice: str | None = None
    answers: tuple = ()
    greeting_digest: str | None = None
    voice_reply: VoiceReply | None = field(default=None, repr=False)
    last_voice_digest: str | None = field(default=None, repr=False)
    voice_retry: bool = False
    opening_audio_first: bool = False
    skip_opening_audio: bool = False

    @property
    def ready(self):
        return self.stage == 'ready'

    @property
    def voice_prompt(self):
        if not self.audio_enabled:
            return None
        if (self.opening_audio_first and not self.skip_opening_audio
                and self.stage == 'welcome' and self.phase == 'image'):
            return 'mode', self.revision + 1
        if not prompt_labels(self.stage) or (self.stage == 'mode' and not self.opening_audio_first):
            return None
        if self.phase == 'text':
            return self.stage, self.revision
        if self.phase == 'waiting' and self.prompt_revision is not None:
            return self.stage, self.prompt_revision
        return None


@dataclass(frozen=True)
class Message:
    stage: str
    kind: str
    revision: int
    text: str = ''
    choice_id: str | None = None


def pending(state, *, welcome=WELCOME):
    if state.stage in ('ready', 'held', 'stopped', 'human') or state.phase == 'waiting':
        return None
    if state.stage == 'welcome':
        if state.phase not in ('image', 'text', 'audio'):
            raise ValueError('Unknown welcome phase')
        text = welcome if state.phase == 'text' else ''
        if state.opening_audio_first and state.phase == 'audio':
            text = WELCOME_V8_AUDIO
        return Message('welcome', state.phase, state.revision, text)
    if state.stage == 'mode' and state.phase == 'text':
        return Message('mode', 'text', state.revision,
                       MODE_PROMPT if state.opening_audio_first else LEGACY_MODE_PROMPT)
    if state.stage == 'mode' and state.phase == 'audio' and state.opening_audio_first:
        return Message('mode', 'audio', state.revision, VOICE_RETRY + ' ' + SPOKEN_MODE_PROMPT)
    if state.stage.startswith('review_') and state.phase in ('audio', 'text'):
        text = review_text(state.stage, state.deferred_choice)
        if state.phase == 'audio' and state.voice_retry:
            text = VOICE_RETRY + ' ' + text
        return Message(state.stage, state.phase, state.revision,
                       text)
    if state.stage not in QUESTIONS or state.phase not in ('text', 'audio'):
        raise ValueError('Unknown question phase')
    question = QUESTIONS[state.stage][0]
    text = question if state.phase == 'text' else ''
    if state.phase == 'audio' and state.voice_retry:
        text = VOICE_RETRY + ' ' + question
    return Message(state.stage, state.phase, state.revision, text)


def _advance(state, choice, *, audio_first=False):
    options = QUESTIONS[state.stage][1]
    value = options[int(choice) - 1]
    stage = {'motive': 'visit', 'visit': 'exams',
             'exams': 'exam_kind' if value == 'sim' else 'ready',
             'exam_kind': 'ready'}[state.stage]
    phase = 'audio' if audio_first and state.audio_enabled and stage != 'ready' else 'text'
    return replace(state, stage=stage, phase=phase, revision=state.revision + 1,
                   prompt_revision=None, deferred_choice=None,
                   answers=state.answers + ((state.stage, value),))


def acknowledge(state, *, revision, outcome, audio_first=False):
    if type(revision) is not int or revision != state.revision or pending(state) is None:
        return state
    can_fallback = not (state.opening_audio_first and state.stage == 'welcome')
    if outcome != 'accepted' and not (
            outcome == 'rejected' and audio_first and state.phase == 'audio' and can_fallback):
        return replace(state, stage='held', phase='text', revision=state.revision + 1,
                       deferred_choice=None, voice_reply=None, voice_retry=False)
    if audio_first:
        if state.stage == 'welcome':
            if state.opening_audio_first and state.phase == 'audio':
                return replace(state, phase='image', revision=state.revision + 1)
            if state.opening_audio_first:
                return replace(state, stage='mode', phase='text', revision=state.revision + 1)
            if state.phase == 'image':
                return replace(state, phase='audio' if state.audio_enabled else 'text',
                               revision=state.revision + 1)
            return replace(state, stage='mode', phase='text', revision=state.revision + 1)
        if state.phase == 'audio':
            return replace(state, phase='text', revision=state.revision + 1)
        return replace(state, phase='waiting', prompt_revision=state.revision,
                       revision=state.revision + 1)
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


def answer(state, *, prompt_revision, choice, audio_first=False):
    # A fast response may arrive while the matching question's audio is pending.
    # Retain the first valid choice; never let the next question overtake audio.
    if (type(prompt_revision) is not int or prompt_revision != state.prompt_revision
            or type(choice) is not str
            or choice not in tuple(str(i+1) for i in range(len(prompt_labels(state.stage))))):
        return state
    if audio_first:
        state = replace(state, voice_reply=None, voice_retry=False)
    if state.stage == 'mode':
        if not audio_first or state.phase != 'waiting':
            return state
        audio_enabled = choice == '1'
        return replace(state, stage='motive', phase='audio' if audio_enabled else 'text',
                       audio_enabled=audio_enabled, revision=state.revision+1,
                       prompt_revision=None)
    if state.stage.startswith('review_'):
        if not audio_first or state.phase != 'waiting' or state.deferred_choice is None:
            return state
        question = replace(state, stage=state.stage[7:], prompt_revision=None, deferred_choice=None)
        if choice == '2':
            return replace(question, phase='audio' if state.audio_enabled else 'text',
                           revision=state.revision+1)
        return _advance(question, state.deferred_choice, audio_first=True)
    if state.phase not in ('audio', 'waiting') or state.deferred_choice is not None:
        return state
    if audio_first and state.phase == 'waiting':
        return replace(state, stage='review_'+state.stage, phase='audio' if state.audio_enabled else 'text',
                       revision=state.revision+1, prompt_revision=None, deferred_choice=choice)
    if state.phase == 'audio':
        return replace(state, deferred_choice=choice)
    return _advance(state, choice, audio_first=audio_first)


def stop(state, *, human=False):
    return replace(state, stage='human' if human else 'stopped', phase='text',
                   revision=state.revision + 1, prompt_revision=None, deferred_choice=None,
                   voice_reply=None, voice_retry=False)


def to_dict(state):
    from dataclasses import asdict
    data = asdict(state)
    if not state.skip_opening_audio:
        del data['skip_opening_audio']
    return data


def from_dict(data):
    optional = {'greeting_digest', 'voice_reply', 'last_voice_digest', 'voice_retry',
                'opening_audio_first', 'skip_opening_audio'}
    if type(data) is not dict or set(data) | optional != set(Conversation.__dataclass_fields__):
        raise ValueError('Invalid persisted conversation')
    data = dict(data)
    data['answers'] = tuple(tuple(row) for row in data['answers'])
    if data.get('voice_reply') is not None:
        data['voice_reply'] = VoiceReply(**data['voice_reply'])
    state = Conversation(**data)
    if (type(state.revision) is not int or state.revision < 0
            or type(state.audio_enabled) is not bool
            or type(state.voice_retry) is not bool
            or type(state.opening_audio_first) is not bool
            or type(state.skip_opening_audio) is not bool
            or state.skip_opening_audio and not state.opening_audio_first
            or state.last_voice_digest is not None and (
                type(state.last_voice_digest) is not str or not re.fullmatch(r'[0-9a-f]{64}', state.last_voice_digest))
            or state.voice_reply is not None and not (
                state.voice_prompt is not None and state.voice_prompt[1] == state.voice_reply.prompt_revision)
            or state.greeting_digest is not None and (
                type(state.greeting_digest) is not str or not re.fullmatch(r'[0-9a-f]{64}',state.greeting_digest))
            or state.prompt_revision is not None and (
                type(state.prompt_revision) is not int or state.prompt_revision < 0)
            or any(len(row) != 2 or row[0] not in QUESTIONS
                   or row[1] not in QUESTIONS[row[0]][1] for row in state.answers)):
        raise ValueError('Invalid persisted conversation')
    if state.stage.startswith('review_'):
        review_text(state.stage, state.deferred_choice)
    pending(state)
    return state
