"""Administração LOCAL das credenciais fictícias; não existe endpoint HTTP de emissão."""
import argparse
from nexus_adaptacao.access import AccessStore, ROLES


def main():
    parser = argparse.ArgumentParser(description='Credenciais NEXUS — APENAS protótipo local')
    parser.add_argument('--auth-db',default='nexus_acesso_local.sqlite')
    sub=parser.add_subparsers(dest='action',required=True)
    issue=sub.add_parser('issue')
    issue.add_argument('--clinic',required=True)
    issue.add_argument('--role',choices=sorted(ROLES),default='viewer')
    issue.add_argument('--minutes',type=int,default=60)
    revoke=sub.add_parser('revoke')
    revoke.add_argument('--id',required=True)
    ls=sub.add_parser('list')
    ls.add_argument('--clinic')
    args=parser.parse_args()
    store=AccessStore(args.auth_db)
    if args.action=='issue':
        credential=store.issue(args.clinic,role=args.role,ttl_minutes=args.minutes)
        print('Token para teste LOCAL (mostrado só agora; NÃO envie por chat):')
        print(credential.secret)
        print('ID:',credential.credential_id,'| Expira:',credential.expires_at.isoformat())
    elif args.action=='revoke':
        print('Credencial revogada' if store.revoke(args.id) else 'Credencial inexistente ou já revogada')
    else:
        for entry in store.list_credentials(args.clinic):
            print(entry['credential_id'],entry['clinic_id'],entry['role'],
                  'expira em',entry['expires_at'],'revogada:',entry['revoked_at'] is not None)


if __name__=='__main__':main()
