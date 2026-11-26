import pytest
from pydantic import ValidationError

from pmtriage.proposals import FileBugProposal

VALID = {
    "target": "ubuntu/+source/brial",
    "title": "t",
    "body": "b",
    "tags": ["tenacious", "update-excuse"],
    "subscribers": ["ubuntu-archive"],
}


def test_valid_proposal_round_trips_through_json():
    proposal = FileBugProposal.model_validate(VALID)
    assert FileBugProposal.model_validate_json(proposal.model_dump_json()) == proposal


@pytest.mark.parametrize(
    "change",
    [
        {"subscriber": ["ubuntu-archive"]},  # the old pipeline's misspelling
        {"tags": "update-excuse"},  # a string, not a list
        {"target": "brial"},  # not a Launchpad source target
        {"title": ""},
    ],
    ids=["unknown-key", "tags-not-list", "bad-target", "empty-title"],
)
def test_invalid_proposal_is_refused(change):
    with pytest.raises(ValidationError):
        FileBugProposal.model_validate({**VALID, **change})
