# Independent PR129 mutation review — two controlled-error gaps

25/10/2026. Fixed original SHA c1baf03e8ce8bf82923d524602b8edd31ab1fb2a, per issue128. Skynet owns the contract; this review changes NO analyst/* or LINK source. Engenheiro notified before testing. Morpheus adds only tests and evidence.

Executed 15 unittest cases: 7 original focal tests PASS; 8 new independent tests: 6 PASS, 2 ERROR, zero skips. Exit1 is intentionally preserved. The two tests specify desired ContractError rejection; they are NOT marked expectedFailure or converted to passing assertions of broken behavior.

Reproductions:
- Deep-copy a valid AnalystCommand, then object.__delattr__(command, 'message_id'). validate_command calls command.__post_init__, which raises AttributeError because message_id is missing.
- Deep-copy a valid AnalystProfile, then object.__delattr__(profile, 'allowed_activities'). validate_command calls profile.__post_init__, which raises AttributeError because allowed_activities is missing.

Classification: exception-normalization/robustness gaps for artificially malformed in-process DTOs. No accepted invalid command, authorization bypass, remote exploit, secret leak or operational execution demonstrated. Normal constructors require these fields; exploitation from wire input is NOT established. Whether such DTOs belong to the supported boundary is a Skynet design decision. If that boundary promises safe rejection for malformed objects, narrowly normalize missing-attribute errors or explicitly validate field presence, preserving real programmer failures; avoid a broad exception swallow without review.

Six passing additions cover post-construction malformed values, malformed activities/activation/version, adulterated authorized_task field types, independent host authority resisting a valid-looking task mutation, expiry/revocation revalidation and nonmutation of inputs. Original seven tests cover identity/scope/time/strict types. Tests are pure Python, not authentication, transport, executor, durable deduplication, ACK/readback or PostgreSQL proof.

Reproduction from a clean checkout of the fixed base plus this test:

```
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tools/morpheus_lab python -m unittest analyst.test_command_contract test_command_mutation_review -v
```

Four original files were reconstructed via GitHub and verified by Git blob before final interpretation: command_contract, task_interface, worker_contract and original command tests. analyst/link are namespace packages in this base; no substituted implementation or fixture loader used. Source hashes are in MORPHEUS_PR129_MUTATION_SOURCES_20261025.json. Python3.12.14. No production state or provider access.

Next: Skynet decides missing-field boundary behavior; after its reviewed fix or explicit exclusion, rerun the exact cases against the new SHA. Engenheiro reviews independent evidence. LINK still needs authorized transport, distinct authenticated identities, execution and durable ACK/readback before issue128 acceptance. Existing ChangeStore work remains preserved in5e2e750, not overwritten or resumed under conflicting priority.

Lab HEADc2d1646 and Renderlive d7a1211/dep-dbeigrjncjis73ec1d1g rechecked. Issue127 superseded by128; the separately approved clinic policy is two patient decisions and300s offer TTL, no deployment implied. No merge/deploy/DDL/provider/credential/cost.
