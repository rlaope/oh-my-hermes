"""Ship the regression witness as inert verification-gate companion data."""

from importlib.resources import files

SKILL_NAME = "verification-gate"
TOOLKIT_DIR = "verification_gate_toolkit"
TOOLKIT_RESOURCES = ("README.md", "scripts/witness.py")


def verification_gate_support_templates():
    from .support_files import SkillSupportTemplate, validate_support_templates

    root = files("omh.skills").joinpath(TOOLKIT_DIR)
    templates = []
    for relative in TOOLKIT_RESOURCES:
        with root.joinpath(relative).open("rb") as stream:
            raw = stream.read(1_048_577)
        if len(raw) > 1_048_576:
            raise ValueError("verification gate toolkit resource exceeds size limit")
        templates.append(SkillSupportTemplate(SKILL_NAME, "toolkit/" + relative, raw.decode("utf-8")))
    return validate_support_templates(templates)
