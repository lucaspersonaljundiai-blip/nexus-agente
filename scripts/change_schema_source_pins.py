"""SHA-256 integrity pins for the original 2026-11-14 review source.

Git SHA-1 blob identifiers are retained as historical provenance, not as the
integrity algorithm. All SHA-256 values were computed from the exact pinned
GitHub blobs at SOURCE_COMMIT. Do not regenerate them from an unreviewed
checkout. This module does not connect to PostgreSQL or grant approval.
"""
import hashlib
from pathlib import Path

SOURCE_COMMIT = 'c6f62460b74880c54cea356b0260f12434167c21'
# relative path -> (original Git blob identity, SHA-256 of original raw bytes)
PINS = {
    "nexus_integrado/nexus_adaptacao/family_contacts_pg.py": ("7d1fc29373310ec8356a96e876e8dc9c9ac7f0eb", "4b87c0c681c2f7631ed1288e8824d8d2fbdbcf7ab85cd93300e542c5f6e7174a"),
    "nexus_integrado/nexus_adaptacao/family_pilot_pg.py": ("16d7025c4384944f78bc9980ba5d259ecdf5f6ab", "e55643a891d87afbafa121e6cc016ec134f789bff18ea5b7af00637c5a45e86a"),
    "nexus_integrado/nexus_adaptacao/family_pilot_receipts.py": ("98b5c452a3fe1a206198a8d3793419b552410938", "652c98b4d085318df8569f2ff157b0e344fde2d618837d4684d26e711e200f52"),
    "nexus_integrado/nexus_adaptacao/family_pilot_window.py": ("dabacd759118bc62c45453809d305dcf7fdf2d80", "4583c3295f16caa0b8f830906a105567a152cbbef79e80e528222fd5c8ee1299"),
    "nexus_integrado/nexus_adaptacao/google_write_policy_pg.py": ("2681a06c41a86d7ca49dece88e4ec302d927930f", "ecfadcdeb8f45cfe54afc4b53d8911beef4768cff88189164cbdfdc48fc9a1ac"),
    "nexus_integrado/sql/family_calendar_audit_outcomes_v1.sql": ("d85f15c8ed8f27d572f237bb5b844a6f3f2a23d1", "c169875983f2fbb1ce38ae487a78bad84ce92a16f075eedcd1ac4d2db731cbf3"),
    "nexus_integrado/sql/family_calendar_availability_v1.sql": ("d9f6ce8ae155e63a00ce9fb7373845a517e0d6e0", "7e6b7281aad71c062f2e0b38aeaec42ce9bb78e4dad530cbdbb962fff4bf50f0"),
    "nexus_integrado/sql/family_calendar_write_v1.sql": ("ed9fd0ca117370dc4a627dfc1a4aa4d85ed8fbfc", "495ac906412ef0f7475788a0f39cf2bbc0bbed8462af29121a065ca71822c2db"),
    "nexus_integrado/sql/family_cancel_integration_v3.sql": ("bc3e62c20d39f67f72dc222ed50f81c701f9afb0", "85b624583c24b764343e3c1fbe6b529b5e3c7958fed6652fa560d9855ac37b7d"),
    "nexus_integrado/sql/family_confirmation_provenance_v1.sql": ("7d7712d430ca73fe0c1653b0745f87c8e34d2b4d", "ba7eba6cb6d97dc0a2418f1fc22a74060380792ea33361f634596b85c71c302c"),
    "nexus_integrado/sql/family_pilot_window_twohour_REVIEW_ONLY.sql": ("6b487f3e3b6b7d825afa7c7c55cb861aef464485", "2cf496bd477022d73784a6ffd55800f6d464791a37e9269c491be60d3561f61d"),
    "nexus_integrado/sql/family_reschedule_integration_v3.sql": ("47aa15fbc46f11af4537635167ee0233f2dce97c", "000b43a5a593806e4276658da451987b27809fde740cb99c31cd2a2975238b4c"),
    "nexus_integrado/sql/morpheus_changes_base_extracted.sql": ("28a0d3dc3ff966ec2cf52f0e34d8b36648bfc0bc", "cc075afdb05ae2a290805958d8cbcd84a7871751f26f8ee2730ad7aaa080e891"),
    "nexus_integrado/sql/morpheus_changes_occupancy_v2.sql": ("ce963dd3bb7aa7d5c849f506d342260579c0642b", "32ac46f25ecdd1e263c98834df1257c0240f474cca97f0ddf4f0bed0cd46e2b3"),
    "nexus_integrado/sql/pilot_refresh_fence_REVIEW_ONLY.sql": ("673e68fd98d105aa00d2db7e5c4592812937dc25", "07585e2c41eeb4d90943e0c5574526808ecf157862243b6202873a74125d8f15"),
    "nexus_integrado/sql/pilot_shared_create_occupancy_v3.sql": ("67a8cdfcfaf244551422ddc47af53e289c9755cb", "294c35edd8372306f2647853a8956763cc7f46b4a631cd1285c9419fe64e2294"),
    "nexus_integrado/sql/trinity_test_booking_claim_confirmed_v2.sql": ("30f8dbea940518f9b22b6dd2e4fca639289e6ceb", "b6ad461a4478856322461f52add29da5639c9506fb9eba173b54e2ef015ab635"),
    "nexus_integrado/sql/trinity_test_booking_claim_origin_release_v1.sql": ("e017b7d7d689bb0279e90a5a171238d546bd5220", "7a70d9c6f74207d2b34375c7a21a7fe0aadc7308df4db7b50236a28d3ed3e856"),
    "sql/trinity_test_booking_claim.sql": ("516f874529971d28452f82538156d0ce18bbe010", "a7ef9dd9453865a00b1fd90c3a4a183bf6520c993d64180bab630cf890b04900"),
}


def verified_bytes(root, relative):
    """Only read a pinned regular file beneath the selected reviewed root."""
    if relative not in PINS:
        raise ValueError("Unreviewed source path")
    root = Path(root).resolve(strict=True)
    path = root / relative
    if any((root / Path(*Path(relative).parts[:i])).is_symlink()
           for i in range(1, len(Path(relative).parts) + 1)):
        raise ValueError("Symlink source refused")
    if not path.is_file() or not path.resolve(strict=True).is_relative_to(root):
        raise ValueError("Unreviewed source location")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[relative][1]:
        raise ValueError("Reviewed source SHA-256 mismatch: " + relative)
    return data


def verify_manifest(root, manifest):
    """Require the exact reviewed inventory and verify all bytes before use."""
    if (type(manifest) is not dict or manifest.get("source_commit") != SOURCE_COMMIT
            or not isinstance(manifest.get("files"), list)):
        raise ValueError("Exact reviewed source commit required")
    entries = manifest["files"]
    if len(entries) != len(PINS):
        raise ValueError("Exact reviewed source inventory required")
    observed = {}
    for entry in entries:
        if (type(entry) is not dict or set(entry) != {"path", "git_blob"}
                or type(entry["path"]) is not str or entry["path"] in observed):
            raise ValueError("Invalid or duplicate source entry")
        observed[entry["path"]] = entry["git_blob"]
    if observed != {name: pair[0] for name, pair in PINS.items()}:
        raise ValueError("Reviewed source inventory or Git identity mismatch")
    for relative in PINS:
        verified_bytes(root, relative)
