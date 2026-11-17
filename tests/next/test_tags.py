from pmtriage import tags


def test_each_case_has_its_own_case_tag():
    case_tags = list(tags.CASE_TAG.values())
    assert len(case_tags) == len(set(case_tags))


def test_no_case_tag_is_also_a_shared_extra_tag():
    """Ticket 04: a shared tag such as ``nbs`` must never identify a case,
    or a bug for one case would count as reporting another."""
    extras = {tag for extra in tags.EXTRA_TAGS.values() for tag in extra}
    assert extras.isdisjoint(tags.CASE_TAG.values())


def test_extra_tags_are_only_for_known_cases():
    assert set(tags.EXTRA_TAGS) <= set(tags.CASE_TAG)


def test_leftover_binary_bug_tags():
    assert tags.for_case("leftover-binary", "tenacious") == [
        "tenacious",
        "update-excuse",
        "nbs",
        "leftover-binary",
    ]
