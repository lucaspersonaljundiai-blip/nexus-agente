"""NEXUS Dentario v0.9: piloto Google Calendar de SOMENTE LEITURA.

Sem webhooks, sem agendador, sem WhatsApp e sem escrita real.
OAuth acontece apenas ao executar 'autorizar' no computador do titular.
O app nunca envia senhas ou tokens ao ChatGPT; token fica em pasta local privada.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from nexus_agenda_google import GoogleCalendarSomenteLeitura
from nexus_engine import ScheduleError, dt
from nexus_monitor_agenda import MonitorAgenda

READ_SCOPES = ("https://www.googleapis.com/auth/calendar.events.readonly",)
DEFAULT_PRIVATE_DIR = Path.home() / ".nexus_dentario_teste"
TOKEN_NAME = "google_token_somente_leitura.json"
DATABASE_NAME = "monitor_piloto_v09.sqlite"


def validate_calendar_id(calendar_id: str) -> str:
    if not isinstance(calendar_id, str) or not calendar_id.strip():
        raise ScheduleError("Informe explicitamente o ID da agenda NEXUS de testes.")
    value = calendar_id.strip()
    if value.lower() in ("primary", "personal", "principal", "default"):
        raise ScheduleError("Por seguranca, nunca use a agenda principal.")
    if any(ord(c) < 33 or c.isspace() for c in value) or len(value) > 250:
        raise ScheduleError("ID da agenda invalido.")
    return value


def prepare_private_dir(base: str | Path = DEFAULT_PRIVATE_DIR) -> Path:
    path = Path(base).expanduser().resolve()
    path.mkdir(mode=stat.S_IRWXU, parents=True, exist_ok=True)
    try:
        if os.name == "posix":
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(fd)
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                    raise PermissionError("Private directory owner mismatch")
                os.fchmod(fd, stat.S_IRWXU)
                if stat.S_IMODE(os.fstat(fd).st_mode) != stat.S_IRWXU:
                    raise PermissionError("Private directory permission mismatch")
            finally:
                os.close(fd)
        else:
            # Preserve the existing non-POSIX behavior; ACL review is separate.
            os.chmod(path, stat.S_IRWXU)
    except OSError as exc:
        raise ScheduleError("Nao foi possivel proteger a pasta de credenciais.") from exc
    return path


def safe_store_token(token_json: str, path: Path) -> None:
    """Write token via atomic replace with permissions 0600; never log it."""
    obj = json.loads(token_json)
    if not isinstance(obj, dict) or not obj.get("token"):
        raise ScheduleError("Token de autorizacao incompleto")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".token-", dir=path.parent)
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token_json)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def get_readonly_credentials(*, credentials_file: str | None = None,
                             state_dir: str | Path = DEFAULT_PRIVATE_DIR,
                             interactive: bool = False):
    """Renew approved OAuth token, or (interactive only) start local-browser OAuth.

    Requires Google-provided packages locally. Does not execute during import.
    Do not run this function in ChatGPT's container.
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise ScheduleError("Instale requirements-google-v09.txt no seu computador") from exc

    folder = prepare_private_dir(state_dir)
    path = folder / TOKEN_NAME
    try:
        creds = Credentials.from_authorized_user_file(str(path), READ_SCOPES) if path.exists() else None
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            safe_store_token(creds.to_json(), path)
            return creds
        if not interactive:
            raise ScheduleError("Autorize o acesso SOMENTE LEITURA antes da verificacao.")
        if not credentials_file or not Path(credentials_file).is_file():
            raise ScheduleError("Necessario arquivo OAuth local credentials.json (nao o envie).")
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_file), READ_SCOPES)
        creds = flow.run_local_server(host="localhost", port=0, open_browser=True)
        if not creds.valid:
            raise ScheduleError("Autorizacao nao concluida.")
        safe_store_token(creds.to_json(), path)
        return creds
    except ScheduleError:
        raise
    except Exception as exc:
        raise ScheduleError("Nao foi possivel autorizar ou renovar o acesso de leitura.") from exc


class NexusPilotoLeituraV09:
    """Manual polls with persistent baseline and no automatic clinical actions."""
    def __init__(self, calendar_id: str, *, fetch_page: Callable | None = None,
                 access_token: str | None = None,
                 state_dir: str | Path = DEFAULT_PRIVATE_DIR):
        self.calendar_id = validate_calendar_id(calendar_id)
        self.state_dir = prepare_private_dir(state_dir)
        self.client = GoogleCalendarSomenteLeitura(
            {"dentista-teste": self.calendar_id},
            token=access_token,
            fetch_page=fetch_page,
        )
        self.monitor = MonitorAgenda(self.client, db_path=self.state_dir / DATABASE_NAME)

    def verificar(self, *, now: str, window_start: str, window_end: str) -> dict:
        if not (dt(window_start) < dt(window_end)):
            raise ScheduleError("Intervalo de monitoramento invalido.")
        if not dt(window_start) <= dt(now) <= dt(window_end):
            raise ScheduleError("Agora precisa estar dentro da janela fixa do piloto.")
        outcome = self.monitor.poll(now, window_start, window_end)
        return {
            "modo": "somente_leitura",
            "agendas_verificadas": outcome["agendas_verificadas"],
            "nova_linha_de_base": bool(outcome["novas_linhas_de_base"]),
            "alteracoes_detectadas": outcome["alteracoes_detectadas"],
            "categorias": [a["category"] for a in outcome["alertas"]],
            "revisao_humana": outcome["alteracoes_detectadas"] > 0,
            "mensagens_enviadas": 0,
            "consultas_modificadas": 0,
            "escrita_google_habilitada": False,
        }

    def escrever(self, *args, **kwargs):
        raise ScheduleError("NEXUS v0.9 nao permite alterar eventos reais.")

    def close(self):
        self.monitor.close()


def demo_v09(state_dir: str | Path):
    """Three mock snapshots, no internet and no OAuth."""
    cal = "nexus-ficticio@group.calendar.google.com"
    t0 = "2026-10-20T09:00:00-03:00"
    begin = "2026-10-20T00:00:00-03:00"
    end = "2026-11-20T00:00:00-03:00"
    original = {"id": "ficticio-ana", "status": "confirmed",
                "start": {"dateTime": "2026-10-22T14:00:00-03:00"},
                "end": {"dateTime": "2026-10-22T15:00:00-03:00"}}
    snapshots = [
        [dict(original)],
        [dict(original, status="cancelled")],
        [dict(original, status="cancelled")],
    ]
    index = [0]

    def fake_page(calendar_id, query):
        assert calendar_id == cal
        return {"items": snapshots[index[0]]}

    obj = NexusPilotoLeituraV09(cal, fetch_page=fake_page, state_dir=state_dir)
    try:
        r = []
        for i, now in enumerate((t0, "2026-10-20T09:05:00-03:00", "2026-10-20T09:10:00-03:00")):
            index[0] = i
            r.append(obj.verificar(now=now, window_start=begin, window_end=end))
        return r
    finally:
        obj.close()


def _cli():
    parser = argparse.ArgumentParser(description="NEXUS Dentario v0.9: acesso somente-leitura")
    sub = parser.add_subparsers(dest="command", required=True)
    p_demo = sub.add_parser("demo", help="demonstra sem Internet e sem login")
    p_demo.add_argument("--state-dir", default=None)
    p_auth = sub.add_parser("autorizar", help="OAuth local somente-leitura; abre navegador")
    p_auth.add_argument("--credentials", required=True)
    p_auth.add_argument("--state-dir", default=str(DEFAULT_PRIVATE_DIR))
    p_check = sub.add_parser("verificar", help="uma varredura manual da agenda de teste")
    p_check.add_argument("--calendar-id", required=True)
    p_check.add_argument("--inicio", required=True)
    p_check.add_argument("--fim", required=True)
    p_check.add_argument("--state-dir", default=str(DEFAULT_PRIVATE_DIR))
    args = parser.parse_args()
    try:
        if args.command == "demo":
            if args.state_dir:
                result = demo_v09(args.state_dir)
            else:
                with tempfile.TemporaryDirectory() as private_dir:
                    result = demo_v09(private_dir)
        elif args.command == "autorizar":
            creds = get_readonly_credentials(credentials_file=args.credentials,
                                             state_dir=args.state_dir, interactive=True)
            result = {"autorizado": bool(creds.valid), "permissao": "somente_leitura",
                      "token_impresso": False, "escrita_habilitada": False}
        else:
            creds = get_readonly_credentials(state_dir=args.state_dir, interactive=False)
            obj = NexusPilotoLeituraV09(args.calendar_id, access_token=creds.token,
                                         state_dir=args.state_dir)
            try:
                result = obj.verificar(now=datetime.now(timezone.utc).isoformat(),
                                       window_start=args.inicio, window_end=args.fim)
            finally:
                obj.close()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ScheduleError, ValueError, OSError) as exc:
        print(f"Operacao bloqueada com seguranca: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
