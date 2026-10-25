"""Fail-closed offline composition test for NEXUS PR122 + PR101 + PR104.

This script requires an independently prepared source tree of original repository
files and verifies exact Git blob IDs before importing. No network, database,
WhatsApp, Google, Render, patients, messages, or production changes.

Usage: python tools/trinity_lab/verify_pr122_pr101.py --source-root /path/to/pinned/sources
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import sys
import types
import unicodedata
import unittest
from pathlib import Path

PINNED_FILES = {
    "nexus_integrado/trinity_ux_sender_witness.py":
        "63404af94e5b924f6cc796607f6c9f2592b3a960",  # #122 b018ece
    "nexus_integrado/trinity_ux_tap_audit.py":
        "9da0aa0bd68b3249d813b0c0b80da4bda473ab56",  # #104
    "nexus_integrado/nexus_adaptacao/family_pilot_buttons.py":
        "b547e9a758ce0ce882ea0a0dbe35bdb3d667beb8",  # #101 dbf3836d
    "nexus_integrado/nexus_adaptacao/channel_presentation.py":
        "ce9243d45356bef3429222b63d41bf381615774f",  # #101 dbf3836d
}


# Import order is deliberate: dependencies precede the two consumers.
_IMPORT_ORDER = (
    ("nexus_integrado.trinity_ux_tap_audit",
     "nexus_integrado/trinity_ux_tap_audit.py"),
    ("nexus_integrado.nexus_adaptacao.channel_presentation",
     "nexus_integrado/nexus_adaptacao/channel_presentation.py"),
    ("nexus_integrado.nexus_adaptacao.family_pilot_buttons",
     "nexus_integrado/nexus_adaptacao/family_pilot_buttons.py"),
    ("nexus_integrado.trinity_ux_sender_witness",
     "nexus_integrado/trinity_ux_sender_witness.py"),
)
_PACKAGE_NAMES = ("nexus_integrado", "nexus_integrado.nexus_adaptacao")


def preflight(root: Path) -> dict[str, bytes]:
    """Return verified byte snapshots so a later path swap cannot change imports."""
    snapshots = {}
    for relative, expected in PINNED_FILES.items():
        src = root / relative
        if not src.is_file():
            raise SystemExit(f"BLOCKED missing original source: {relative}")
        data = src.read_bytes()
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\\x00" + data).hexdigest()
        if actual != expected:
            raise SystemExit(f"BLOCKED blob mismatch {relative}: {actual} != {expected}")
        print(f"PIN VERIFIED {relative}: {actual}", flush=True)
        snapshots[relative] = data
    return snapshots


def load_pinned_sources(root: Path, snapshots: dict[str, bytes]):
    """Execute only four verified snapshots; never import unpinned package __init__.

    The original package __init__ imports additional source (rules.py). A normal
    Python import executes that code even if the four leaf blobs were verified.
    In this isolated witness, empty-path package shells prevent filesystem
    discovery; dataclass imports can still resolve their own module identity.
    """
    for name in (*_PACKAGE_NAMES, *(name for name, _ in _IMPORT_ORDER)):
        if name in sys.modules:
            raise SystemExit(f"BLOCKED preloaded module: {name}")

    for package in _PACKAGE_NAMES:
        module = types.ModuleType(package)
        module.__path__ = []
        module.__package__ = package
        sys.modules[package] = module
        if "." in package:
            parent, _, child = package.rpartition(".")
            setattr(sys.modules[parent], child, module)

    for name, relative in _IMPORT_ORDER:
        module = types.ModuleType(name)
        module.__file__ = str(root / relative)
        module.__package__ = name.rpartition(".")[0]
        sys.modules[name] = module
        parent, _, child = name.rpartition(".")
        setattr(sys.modules[parent], child, module)
        exec(compile(snapshots[relative], module.__file__, "exec"), module.__dict__)

    return (
        sys.modules["nexus_integrado.trinity_ux_sender_witness"].witness_sender_then_ux,
        sys.modules["nexus_integrado.nexus_adaptacao.family_pilot_buttons"].build_slot_menu,
        sys.modules["nexus_integrado.nexus_adaptacao.family_pilot_buttons"].build_slot_confirmation,
        sys.modules["nexus_integrado.nexus_adaptacao.family_pilot_buttons"].validate_slot_payload,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True,
                        help="Directory containing the four pinned Python source files")
    args = parser.parse_args()
    root = args.source_root.resolve()
    verified_snapshots = preflight(root)
    (witness_sender_then_ux, build_slot_menu,
     build_slot_confirmation, validate_slot_payload) = load_pinned_sources(root, verified_snapshots)

def sid(i):
    return "NXS1." + format(i, "064x")


def build(labels):
    return build_slot_menu("Escolha o horário fictício", tuple((sid(i), t) for i, t in enumerate(labels)))


def confirmation():
    return build_slot_confirmation("Confirme a consulta fictícia", sid(300), sid(301))


def witness(offer, confirm=None):
    return witness_sender_then_ux(offer, confirmation() if confirm is None else confirm,
                                  validate_sender=validate_slot_payload)


class ActualSenderIntegration(unittest.TestCase):
    def test_two_options_require_two_taps(self):
        result = witness(build(["09:00", "10:00"]))
        self.assertTrue(result.compatible_offline)
        self.assertTrue(result.meets_literal_two_taps)
        self.assertEqual(result.tap_audit.minimum_physical_taps, 2)

    def test_three_options_require_two_taps(self):
        result = witness(build(["09:00", "10:00", "11:00"]))
        self.assertTrue(result.meets_literal_two_taps)
        self.assertEqual(result.tap_audit.displayed_options, 3)

    def test_five_options_three_taps(self):
        result = witness(build([f"{i:02d}:00" for i in range(9, 14)]))
        self.assertTrue(result.compatible_offline)
        self.assertFalse(result.meets_literal_two_taps)
        self.assertTrue(result.meets_two_decisions)
        self.assertEqual(result.tap_audit.minimum_physical_taps, 3)

    def test_long_label_forces_list_even_with_two_options(self):
        result = witness(build(["Consulta em 26/10 às 09h", "10:00"]))
        self.assertTrue(result.compatible_offline)
        self.assertFalse(result.meets_literal_two_taps)
        self.assertEqual(result.tap_audit.minimum_physical_taps, 3)

    def test_exact_duplicate_valid_for_real_sender_rejected_by_witness(self):
        offer = build(["09:00", "09:00"])
        self.assertIsNone(validate_slot_payload(offer))
        result = witness(offer)
        self.assertTrue(result.sender_shape_passed)
        self.assertEqual(result.reason, "offer_ambiguous_visible_titles")
        self.assertFalse(result.compatible_offline)

    def test_unicode_nfc_nfd_real_sender_accepts_witness_rejects(self):
        offer = build(["Clínica 09:00", unicodedata.normalize("NFD", "Clínica 09:00")])
        self.assertIsNone(validate_slot_payload(offer))
        result = witness(offer)
        self.assertTrue(result.sender_shape_passed)
        self.assertEqual(result.reason, "offer_ambiguous_visible_titles")
        self.assertFalse(result.compatible_offline)

    def test_unicode_nfc_nfd_in_list_real_sender_accepts_witness_rejects(self):
        other = ["11:00", "12:00", "13:00"]
        offer = build(["Revisão 09:00", unicodedata.normalize("NFD", "Revisão 09:00"), *other])
        self.assertIsNone(validate_slot_payload(offer))
        result = witness(offer)
        self.assertTrue(result.sender_shape_passed)
        self.assertEqual(result.reason, "offer_ambiguous_visible_titles")

    def test_case_and_whitespace_are_ambiguous_real_sender(self):
        offer = build(["Clínica 09:00", " CLÍNICA 09:00 "])
        self.assertIsNone(validate_slot_payload(offer))
        self.assertEqual(witness(offer).reason, "offer_ambiguous_visible_titles")

    def test_real_sender_rejection_precedes_ambiguity(self):
        offer = build(["09:00", "09:00"])
        offer["interactive"]["action"]["buttons"][0]["reply"]["id"] = "UNSUPPORTED"
        self.assertEqual(witness(offer).reason, "offer_sender_rejected")

    def test_ambiguous_confirmation_real_sender_accepts_witness_rejects(self):
        confirm = confirmation()
        buttons = confirm["interactive"]["action"]["buttons"]
        buttons[1]["reply"]["title"] = "Confirmar"
        self.assertIsNone(validate_slot_payload(confirm))
        self.assertEqual(witness(build(["09:00", "10:00"]), confirm).reason,
                         "confirmation_ambiguous_visible_titles")

    def test_navigation_more_than_eight_rejected_by_builder(self):
        with self.assertRaises(ValueError):
            build([f"{i:02d}:00" for i in range(9, 18)])

    def test_validator_rejects_duplicate_ids_even_if_labels_distinct(self):
        offer = build(["09:00", "10:00"])
        offer["interactive"]["action"]["buttons"][1]["reply"]["id"] = sid(0)
        self.assertEqual(witness(offer).reason, "offer_sender_rejected")

    def test_inputs_never_mutated(self):
        offer = build(["Clínica 09:00", unicodedata.normalize("NFD", "Clínica 09:00")])
        confirm = confirmation()
        frozen = copy.deepcopy((offer, confirm))
        witness(offer, confirm)
        self.assertEqual((offer, confirm), frozen)

    def test_distinct_accented_titles_remain_allowed(self):
        result = witness(build(["Clínica 09:00", "Clínica 10:00"]))
        self.assertTrue(result.compatible_offline)



if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v"])
