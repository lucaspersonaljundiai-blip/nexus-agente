"""Pure V6 intake plan; no transport, persistence or booking authority.

The host must persist each transition and its outbox atomically and bind inbound
events to the current prompt. This module alone MUST NOT enable a live pilot.
Question choices are recovered from V5 family_pilot_pg, not guessed from media.
"""
from dataclasses import dataclass, replace


QUESTIONS = {
    'motive': ('Motivo da consulta: 1. Avaliação; 2. Limpeza; 3. Revisão.',
               ('avaliacao_ficticia', 'limpeza_ficticia', 'revisao_ficticia')),
    'visit': ('É primeira consulta (1) ou retorno (2)?',
              ('primeira_consulta', 'retorno')),
    'exams': ('Vai apresentar exames? 1. Sim; 2. Não; 3. Não sei.',
              ('sim', 'nao', 'nao_sei')),
    'exam_kind': ('Qual exame fictício? 1. Radiografia; 2. Tomografia; 3. Outro.',
                  ('radiografia_ficticia', 'tomografia_ficticia', 'outro_exame_ficticio')),
}


@dataclass(frozen=True)
class Intake:
    stage: str = 'welcome_image'
    revision: int = 0
    waiting_answer: bool = False
    answers: tuple = ()

    @property
    def ready_for_availability(self):
        # This is only questionnaire completion, NEVER permission to book.
        return self.stage == 'ready'


@dataclass(frozen=True)
class Output:
    kind: str
    text: str = ''


def pending(state):
    if state.stage in ('ready', 'stopped', 'human', 'held') or state.waiting_answer:
        return None
    if state.stage in ('welcome_image', 'welcome_audio'):
        return Output(state.stage)
    if state.stage in QUESTIONS:
        return Output('question', QUESTIONS[state.stage][0])
    raise ValueError('Unknown intake stage')


def acknowledge(state, *, revision, outcome):
    """After durable send receipt only; unknown/rejected never advance.

    Repeated receipt revisions do not advance a second stage. Acceptance by
    a provider is not proof of handset delivery or playback.
    """
    if revision != state.revision or pending(state) is None:
        return state
    if outcome != 'accepted':
        return replace(state, stage='held', revision=state.revision + 1)
    if state.stage == 'welcome_image':
        return replace(state, stage='welcome_audio', revision=state.revision + 1)
    if state.stage == 'welcome_audio':
        return replace(state, stage='motive', revision=state.revision + 1)
    return replace(state, waiting_answer=True, revision=state.revision + 1)


def answer(state, *, revision, choice):
    """Only a validated response bound to the exact current question.

    Authentication, freshness, persistent deduplication and prompt correlation
    belong to the host. Never map an unbound old numeric reply to a new question.
    """
    if revision != state.revision or not state.waiting_answer:
        return state
    if state.stage not in QUESTIONS or type(choice) is not str:
        return state
    options = QUESTIONS[state.stage][1]
    if choice not in tuple(str(i + 1) for i in range(len(options))):
        return state
    value = options[int(choice) - 1]
    next_stage = {'motive': 'visit', 'visit': 'exams',
                  'exams': 'exam_kind' if value == 'sim' else 'ready',
                  'exam_kind': 'ready'}[state.stage]
    return replace(state, stage=next_stage, revision=state.revision + 1,
                   waiting_answer=False, answers=state.answers + ((state.stage, value),))


def stop(state, *, human=False):
    return replace(state, stage='human' if human else 'stopped',
                   revision=state.revision + 1, waiting_answer=False)
