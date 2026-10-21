"""B2B clinic qualification for consent-based sales outreach; no scraping/contacting.

Use company-supplied or lawfully obtained non-sensitive aggregate attributes only.
Scores are hypotheses; never assert a lead has been contacted or converted.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class ClinicProfile:
    specialty: str
    monthly_inbound_contacts: int
    bookable_professionals: int
    documented_empty_slots: bool
    manual_scheduling: bool
    decision_maker_opted_in: bool
    uses_existing_calendar: bool

    def __post_init__(self):
        if self.specialty not in {'medicina', 'odontologia', 'fisioterapia', 'psicologia',
                                  'fonoaudiologia', 'nutricao', 'estetica', 'outra'}:
            raise ValueError('Especialidade inválida')
        if type(self.monthly_inbound_contacts) is not int or not 0 <= self.monthly_inbound_contacts <= 1000000:
            raise ValueError('Volume inválido')
        if type(self.bookable_professionals) is not int or not 1 <= self.bookable_professionals <= 10000:
            raise ValueError('Profissionais inválidos')
        for v in (self.documented_empty_slots, self.manual_scheduling,
                  self.decision_maker_opted_in, self.uses_existing_calendar):
            if type(v) is not bool:
                raise ValueError('Campo booleano inválido')


def qualify(profile: ClinicProfile) -> dict:
    if not isinstance(profile, ClinicProfile):
        raise TypeError('Perfil inválido')
    score = (
        (25 if profile.monthly_inbound_contacts >= 500 else 18 if profile.monthly_inbound_contacts >= 200 else 8 if profile.monthly_inbound_contacts >= 50 else 0) +
        (25 if profile.documented_empty_slots else 0) +
        (20 if profile.manual_scheduling else 0) +
        (10 if profile.uses_existing_calendar else 0) +
        (10 if profile.bookable_professionals >= 3 else 5) +
        (10 if profile.decision_maker_opted_in else 0)
    )
    tier = 'alta' if score >= 75 else 'media' if score >= 45 else 'baixa'
    # Explicit opt-in is a contact-control gate, not simply a scoring bonus.
    action = ('convidar_para_diagnostico' if score >= 45 else 'pesquisar_adequacao') if profile.decision_maker_opted_in else 'aguardar_permissao_de_contato'
    return {'score': score, 'priority': tier, 'next_action': action,
            'contact_authorized': profile.decision_maker_opted_in,
            'customer_acquired': False, 'score_is_hypothesis': True}
