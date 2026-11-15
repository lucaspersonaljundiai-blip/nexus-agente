# Existing operator login on the mobile test host

## Connected outcome

Deployed the tested fix on the existing FREE mobile test host as `dep-dbs833ui0phs73cdaatg`, LIVE at `2026-11-14T15:43:50.098156Z`, with unchanged build/start, environment and auto-deploy OFF. The browser showed the new renewal link and normal login page, reached Google's account chooser, and used the previously selected test account. The NEXUS callback explicitly reported **Login concluído. Sua sessão foi criada.** No callback URL/query, code, state, cookie or token is retained in this receipt.

The existing READ page then opened successfully. Automatic review initially rejected its link as a possible consent action; source inspection and a direct inert-GET behavior check proved that GET only returns static HTML and makes no operator, DB, provider or consent call. The same link was allowed after that evidence. No alternate execution path was used.

The distinct **Verificar leitura da agenda** action was then rejected because review judged the actual private Calendar read to need specific trusted authorization. The click was not executed, and no retry, provider request or alternate route followed. The owner's broad authorization remains on record; this is a remaining tool approval boundary, not a failed Google login or proof of token invalidity. Existing READ policy was current in the earlier protected inspection, but actual Calendar READ is still unproved.

Evidence: `docs/evidence/returning-operator-login-live-20261114.json`. Next concrete operation is a bounded next24-hour read of the previously approved NEXUS test calendar, yielding only blocker count (no event title, participant or clinical detail). No new consent, event creation/change, custody approval or pilot START occurred.

Observed live failure: the root mobile page only offered identification and supervised first-admin completion. A fresh browser's pairing was not privately approved, so choosing completion reported that approval was unavailable, even though the existing principal had already been proven active in the private database inspection.

The repository already had `NormalLoginUI` and a normal OIDC login core that requires an existing active approved principal. However, the mobile host omitted its script/start routes from PUBLIC_ROUTES, and the ceremony cookie intercepted its JSON preflight. This made the existing normal login inaccessible from this browser.

## Correction

- Add explicit `/operator/login/renew`, handled by the existing `NormalLoginUI` and normal core with `bootstrap=None`. A prior ceremony cookie does not select first enrollment for this distinct route.
- Add only the exact existing normal UI routes to the mobile whitelist, preserving method, HTTPS origin, CSRF, PKCE/OIDC/nonce, encrypted intent and principal validation.
- Add a discoverable renewal link to the enrollment page. New enrollment and its private approval requirements remain intact; no bootstrap record is created, substituted or promoted.
- Align the ceremony callback core with the already explicit finite pilot session profile, just as the normal factory does. Absent profile still keeps the original short default; the supported finite two-hour profile uses8100 seconds. This does not authenticate an identity or refresh an existing session by itself.

The route only creates a normal preauth challenge until the Google identity is verified and the protected repository acknowledges the session. Unregistered/inactive identities cannot be enrolled by this path. Calendar consent, provider refresh, WRITE flags, clinical scope/config approval and pilot activation remain separate.

## Validation

7 routing/factory regression tests PASS: old-pair cookie with existing login UI, JSON preflight with unauthenticated result and single start challenge, same-origin/method/query rejections, bootstrap rejection by NormalLoginUI, browser-only CSRF/fixed Google redirect, exact mobile whitelist and finite callback profile8100. Modules parse successfully. No database schema/ACL mutation or startup provisioning was added. Initial test run required installing the existing pinned psycopg dependency in the fresh local Python runtime; final7/7 run completed without skips.

Source/test commit: `8f6f3d841d6d8b8722c77a2e67583c7b57e9357d`. Deployment is limited to the existing FREE `nexus-agenda-login-teste` service `srv-dbqgsqgn74is73c5hn40`, with original build/start, auto-deploy OFF and no environment/secret changes. Previous deployment commit `5d7cf7fe132d4bfad6c8a4021819a9224ffa044c` is retained for rollback if the new UI fails verification. Successful deployment alone does not prove completed Google login or operational Calendar READ/WRITE.
