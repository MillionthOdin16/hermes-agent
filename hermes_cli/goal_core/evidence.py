"""Goal evidence compatibility overlay."""


def parse_completion_evidence(text: str):
    from hermes_cli.goals import parse_completion_evidence as _parse_completion_evidence

    return _parse_completion_evidence(text)

