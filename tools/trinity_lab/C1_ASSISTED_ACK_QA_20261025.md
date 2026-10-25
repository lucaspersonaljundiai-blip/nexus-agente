# Trinity — C1: evidence gate for *assisted* GitHub contact

**Scope:** independent, read-only, Python stdlib QA. This checker does not implement LINK's contact protocol, Skynet's GitHub bridge, Morpheus's Store, an agent runtime, authentication, or a durable command queue. It cannot launch chats, issue tasks, or prove E2E.

## Source readback (25 October 2026)

Issue [#134](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/134):

| Direction (self-declared) | Request comment | Receipt ACK comment | correlation_id |
| --- | --- | --- | --- |
| Skynet → Analista | 6404353280 | 6404359090 | `nexus-contact-skynet-analista-20261025T223506Z` |
| Analista → Skynet | 6404418764 | 6404448564 | `nexus-contact-analista-skynet-20261025T224133Z` |

The connector returned the same authenticated GitHub `user.login=lucaspersonaljundiai-blip` in all four comments and `created_at=null`; do not claim actor identity, ordering, latency, or independent automatic execution from that metadata. LINK's [assisted v1 protocol](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/134#issuecomment-6404641371) and the [Engenheiro's independent review](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/134#issuecomment-6404486901) remain authoritative for the **assisted-only** milestone.

## Validator

Run offline against a *curated* four-comment JSON snapshot (array of `{id, url, body, user: {login}}`) from GitHub issue #134:

```bash
python -B tools/trinity_lab/c1_assisted_evidence.py < four_comments.json
python -B -m unittest discover -s tools/trinity_lab -p 'test_c1_assisted_evidence.py' -v
```

The verifier enforces one request and one ACK in each direction, canonical repository/issue/IDs, unique correlations, exact `mensagem_original` URL, declared reply direction, and presence of authenticated GitHub login. It accepts the two historical `TESTE_ASSISTIDO` records and the proposed `CONTATO_ASSISTIDO` format. It rejects malformed/duplicate fields and orphan or duplicated ACKs, returning nonzero status on failure. The test fixtures retain exact *structured fields and comment IDs*, not the complete prose of the original comments; for operational readback use the complete snapshot, not a hand-edited sample.

`PASS_CONTATO_ASSISTIDO` means **only** two document-level, human-assisted exchanges; even separate GitHub usernames would not prove distinct active ChatGPT agents. Flags for independent chat identities, automatic invocation, executed command, atomic claim and worker-durable ACK are always `false` and are out of scope. A raw GitHub comment is not an atomic claim, as demonstrated in [Trinity PR #150](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/150).

## Next genuine C1 gate

LINK and Skynet must identify separate invokable principals/hosts and show an authorized command moving **without manual session activation**, with safe exclusive claim, executed result, independently read persisted ACK, and recovery behavior. Resource isolation, secrets, deploy, and any writes into the clinical PostgreSQL require separate authorization. Engenheiro/Guardião security review required. No claim of those gates is made by this QA change.

The branch changes only Trinity QA files. No webhook, OAuth, PostgreSQL, Render, credentials, external messages, merge, deployment, or additional expense.
