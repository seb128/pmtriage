"""Stored payloads (ticket 03): class name and schema version on every
payload; new writes use the current class and refuse unknown keys; stored
payloads are never rewritten; reading runs the upgrade chain, then validates
with the current class."""

import datetime
import sqlite3
import typing

import pytest
from pydantic import BaseModel, ValidationError

from pmtriage import payloads
from pmtriage.cases.leftover_binary import Leftover, LeftoverCondition
from pmtriage.facts import PackageFacts
from pmtriage.model import Model
from pmtriage.proposals import UpdateOtherProposal
from pmtriage.store import DB_NAME, Store, StoreError

from .fakes import package_facts

# Stored by the live dry run of 2026-11-18, before the field was split.
LEFTOVER_CONDITION_V1 = (
    '{"new_version":"0.9.0+dfsg2-1","leftovers":[{"binary":"libifcopenshell0.8.1",'
    '"from_version":"0.8.1+dfsg1-10build1",'
    '"architectures":["amd64","amd64v3","arm64","ppc64el","s390x"]}]}'
)

# Stored by the live dry run of 2026-11-18, before linked bugs were read.
PACKAGE_FACTS_V1 = (
    '{"source":"ifcopenshell","old_version":"0.8.1+dfsg1-10","new_version":"0.9.0+dfsg2-1",'
    '"reasons":["autopkgtest","cruft","missingbuild"],"current_age":2.5836574074074075,'
    '"old_binaries_left":[{"architecture":"amd64","binaries":["libifcopenshell0.8.1"],'
    '"from_version":"0.8.1+dfsg1-10build1"}],'
    '"old_binaries":{"0.8.1+dfsg1-10build1":["libifcopenshell0.8.1"]}}'
)

# The shape slices 3 to 7 wrote, before build facts were read (slice 8).
PACKAGE_FACTS_V2 = (
    '{"source":"eclib","old_version":"20250122-2","new_version":"20260707-4",'
    '"reasons":["cruft","missingbuild"],"current_age":40.2,'
    '"old_binaries_left":[{"architecture":"riscv64","binaries":["libec14"],'
    '"from_version":"20250627-1"}],'
    '"old_binaries":{"20250627-1":["libec14"]},"linked_bugs":[2175102]}'
)

# The shape slice 3 (ad0ade2) wrote, before tasks carried their package.
BUG_COVERAGE_INPUT_V1 = (
    '{"blockage_start":"2026-10-15T14:40:17.721693Z","bug":{"created":"2026-10-20T10:00:00Z",'
    '"description":"","id":2100001,"tags":["leftover-binary"],"tasks":['
    '{"series":null,"status":"New","target":"eclib (Ubuntu)"},'
    '{"series":"tenacious","status":"New","target":"eclib (Ubuntu Tenacious)"},'
    '{"series":null,"status":"New","target":"eclib (Debian)"},'
    '{"series":null,"status":"New","target":"eclib"}],"title":"leftover"},'
    '"devel_series":"tenacious","problem":{"architectures":["amd64"],"case":"leftover-binary",'
    '"source":"eclib","version":"20260707-4"}}'
)

# Stored by a live dry run of 2026-11-25 (slice 13a).
BUG_COVERAGE_INPUT_V2 = (
    '{"blockage_start":"2026-10-31T13:40:19.333625Z","bug":{"created":"2026-11-24T20:15:31.654413Z",'
    '"description":"libsub-exporter-perl 0.992-1 cannot migrate: amd64 in main cannot depend on '
    'libparams-someutil-perl in universe","id":2175789,"tags":["update-excuse"],"tasks":['
    '{"package":"libsub-exporter-perl","series":null,"status":"New",'
    '"target":"libsub-exporter-perl (Ubuntu)"}],'
    '"title":"libsub-exporter-perl 0.992-1: component mismatch"},"devel_series":"tenacious",'
    '"problem":{"architectures":["amd64"],"case":"mir-requirement",'
    '"source":"libsub-exporter-perl","version":"0.992-1"}}'
)

# Stored by the live dry run of 2026-11-18 (slice 3, ad0ade2).
COVERAGE_V1 = (
    '{"blockage_start":"2026-11-08T13:31:12.535602Z","candidates":[],'
    '"failed_lookups":[],"measure_only":[]}'
)

# Stored by the full dry run of 2026-11-20 (slice 8, run 30).
PACKAGE_FACTS_V3 = (
    '{"builds":{"candidate":[{"architecture":"amd64","build_log_url":null,'
    '"dependencies":null,"series":"tenacious","state":"Failed to build"}],'
    '"missing":[{"architecture":"amd64","state":"builder-fault"}],"release":null},'
    '"current_age":10.04840277777778,"linked_bugs":[],"missing_builds":[],'
    '"new_version":"6.0.2-2","old_binaries":{},"old_binaries_left":[],"old_version":null,'
    '"reasons":["autopkgtest","no-binaries"],"source":"node-queue"}'
)

# Stored by the full dry run of 2026-11-20 (slice 9, run 32), before logs were read.
PACKAGE_FACTS_V4 = (
    '{"builds":{"candidate":[{"architecture":"amd64","build_log_url":"https://launchpad.net/'
    "ubuntu/+source/fontpens/0.4.0-1/+build/33905326/+files/buildlog_ubuntu-tenacious-amd64."
    'fontpens_0.4.0-1_BUILDING.txt.gz","dependencies":null,"series":"tenacious",'
    '"state":"Failed to build"}],"missing":[{"architecture":"amd64","state":"failed"}],'
    '"release":[{"architecture":"amd64","build_log_url":"https://launchpad.net/ubuntu/+source/'
    "fontpens/0.3.0-1build1/+build/32162700/+files/buildlog_ubuntu-resolute-amd64.fontpens_"
    '0.3.0-1build1_BUILDING.txt.gz","dependencies":null,"series":"resolute",'
    '"state":"Successfully built"}]},"current_age":16.855706018518518,"linked_bugs":[],'
    '"missing_build_on":[{"architecture":"amd64","binaries":["python3-fontpens"],'
    '"from_version":"0.3.0-1build1"}],"missing_builds":["amd64"],"new_version":"0.4.0-1",'
    '"old_binaries":{"0.3.0-1build1":["python3-fontpens"]},"old_binaries_left":[],'
    '"old_version":"0.3.0-1build1","reasons":["autopkgtest","missingbuild"],"source":"fontpens"}'
)

# Stored by slice 11's run 37 (2026-11-21), before the unsatisfiable
# dependency lines were read.
PACKAGE_FACTS_V5 = (
    '{"builds":null,"current_age":17.815625,"linked_bugs":[],"missing_build_on":[],'
    '"missing_builds":[],"new_version":"51+2","old_binaries":{},"old_binaries_left":[],'
    '"old_version":"50+3","reasons":["depends"],"source":"meta-gnome"}'
)

# Stored by slice 12's run 39 (2026-11-21), before the items an excuse
# waits on were read.
PACKAGE_FACTS_V6 = (
    '{"builds":null,"current_age":18.9678125,"linked_bugs":[],"missing_build_on":[],'
    '"missing_builds":[],"new_version":"3.0.0-2","old_binaries":{},"old_binaries_left":[],'
    '"old_version":"2.0.0-1","reasons":[],"source":"aetos","unsatisfiable":[]}'
)

# Stored by run 43 (2026-11-23), before the main-on-universe lines were read.
PACKAGE_FACTS_V7 = (
    '{"blocked_by":["rust-derive-builder-core"],"builds":null,"current_age":17.971967592592595,'
    '"linked_bugs":[],"migrate_after":[],"missing_build_on":[],"missing_builds":[],'
    '"new_version":"0.20.2-3","old_binaries":{},"old_binaries_left":[],'
    '"old_version":"0.20.2-1","reasons":["depends"],"source":"rust-derive-builder-macro",'
    '"unsatisfiable":[]}'
)

#: As run 57 stored it (slice 13b), before the candidate flag, block
#: bugs and Debian status.
PACKAGE_FACTS_V8 = (
    '{"blocked_by":[],"builds":null,"component_mismatches":[],"current_age":4.83,'
    '"linked_bugs":[],"migrate_after":["perl"],"missing_build_on":[],"missing_builds":[],'
    '"new_version":"1.22-1ubuntu3","old_binaries":{},"old_binaries_left":[],'
    '"old_version":null,"reasons":["block"],"source":"libdbd-mariadb-perl",'
    '"unsatisfiable":[]}'
)

# Stored by slice 6 (2026-11-19), before a proposal could assign the bug.
FILE_BUG_PROPOSAL_V1 = (
    '{"target":"ubuntu/+source/eclib","title":"eclib 20260707-4: remove leftover binary '
    'libec14 from -proposed","body":"eclib 20260707-4 in tenacious-proposed cannot migrate.\\n",'
    '"tags":["tenacious","update-excuse","nbs","leftover-binary"],'
    '"subscribers":["ubuntu-archive"]}'
)

# Stored by slice 11's run 38 (2026-11-21), before a bug could have
# tasks on other packages.
FILE_BUG_PROPOSAL_V2 = (
    '{"assignee":null,"body":"klepto 0.2.8-2 fails to build from source in '
    'tenacious-proposed.\\n","subscribers":[],"tags":["tenacious","update-excuse","ftbfs"],'
    '"target":"ubuntu/+source/klepto","title":"klepto 0.2.8-2 FTBFS"}'
)
#: As run 44 stored it, before ``open_task``.
UPDATE_OTHER_PROPOSAL_V1 = (
    '{"add_tags":["tenacious","update-excuse"],"add_task":{"assignee":"debcrafters-packages",'
    '"status":null,"target":"ubuntu/+source/paramiko"},"bug":2138736,"comment":"paramiko '
    '5.0.0-1 in tenacious-proposed now needs python-invoke in main.","subscribers":[]}'
)

#: A join as slice 13a stored it, before ``reopen_task``.
UPDATE_OWN_PROPOSAL_V1 = (
    '{"add_tags":[],"add_task":{"assignee":"debcrafters","status":null,'
    '"target":"ubuntu/+source/python-fabric"},"bug":3000001,"comment":"python-fabric 3.2-1 '
    'in tenacious-proposed needs python-invoke in main too.","open_task":'
    '"ubuntu/+source/python-invoke","shared_key":"python-invoke","subscribers":[]}'
)


#: One stored example per old payload version: (class name, version) -> JSON.
OLD_EXAMPLES = {
    ("LeftoverCondition", 1): LEFTOVER_CONDITION_V1,
    ("PackageFacts", 1): PACKAGE_FACTS_V1,
    ("PackageFacts", 2): PACKAGE_FACTS_V2,
    ("PackageFacts", 3): PACKAGE_FACTS_V3,
    ("PackageFacts", 4): PACKAGE_FACTS_V4,
    ("PackageFacts", 5): PACKAGE_FACTS_V5,
    ("PackageFacts", 6): PACKAGE_FACTS_V6,
    ("PackageFacts", 7): PACKAGE_FACTS_V7,
    ("PackageFacts", 8): PACKAGE_FACTS_V8,
    ("FileBugProposal", 1): FILE_BUG_PROPOSAL_V1,
    ("FileBugProposal", 2): FILE_BUG_PROPOSAL_V2,
    ("UpdateOtherProposal", 1): UPDATE_OTHER_PROPOSAL_V1,
    ("UpdateOwnProposal", 1): UPDATE_OWN_PROPOSAL_V1,
    ("BugCoverageInput", 1): BUG_COVERAGE_INPUT_V1,
    ("BugCoverageInput", 2): BUG_COVERAGE_INPUT_V2,
    ("Coverage", 1): COVERAGE_V1,
}


def test_package_facts_v1_reads_with_no_linked_bugs():
    loaded = payloads.load("PackageFacts", 1, PACKAGE_FACTS_V1)
    assert loaded.linked_bugs == []
    assert loaded.source == "ifcopenshell"


@pytest.mark.parametrize("version", [1, 2])
def test_package_facts_before_v3_read_as_build_facts_not_recorded(version):
    # Not recorded, never "nothing missing" or "no builds": an old run has
    # no build group in its summary.
    loaded = payloads.load("PackageFacts", version, OLD_EXAMPLES[("PackageFacts", version)])
    assert loaded.missing_builds is None
    assert loaded.builds is None


@pytest.mark.parametrize("version", [1, 2, 3])
def test_package_facts_before_v4_read_as_missing_build_lines_not_recorded(version):
    loaded = payloads.load("PackageFacts", version, OLD_EXAMPLES[("PackageFacts", version)])
    assert loaded.missing_build_on is None


def test_package_facts_v4_read_as_build_logs_not_read():
    loaded = payloads.load("PackageFacts", 4, PACKAGE_FACTS_V4)
    [amd64] = loaded.builds.missing
    assert (amd64.state, amd64.fail_stage, amd64.log) == ("failed", None, None)


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
def test_package_facts_before_v6_read_as_unsatisfiable_lines_not_recorded(version):
    # Not recorded, never "every dependency satisfiable".
    loaded = payloads.load("PackageFacts", version, OLD_EXAMPLES[("PackageFacts", version)])
    assert loaded.unsatisfiable is None


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6])
def test_package_facts_before_v7_read_as_waited_items_not_recorded(version):
    loaded = payloads.load("PackageFacts", version, OLD_EXAMPLES[("PackageFacts", version)])
    assert (loaded.blocked_by, loaded.migrate_after) == (None, None)


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6, 7])
def test_package_facts_before_v8_read_as_mismatch_lines_not_recorded(version):
    # Not recorded, never "no main-on-universe line".
    loaded = payloads.load("PackageFacts", version, OLD_EXAMPLES[("PackageFacts", version)])
    assert loaded.component_mismatches is None


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6, 7, 8])
def test_package_facts_before_v9_read_as_candidate_hints_and_debian_not_recorded(version):
    loaded = payloads.load("PackageFacts", version, OLD_EXAMPLES[("PackageFacts", version)])
    assert (loaded.is_candidate, loaded.block_bugs, loaded.debian) == (None, None, None)


@pytest.mark.parametrize("version", [1, 2])
def test_file_bug_proposals_before_v3_read_as_one_task(version):
    loaded = payloads.load("FileBugProposal", version, OLD_EXAMPLES[("FileBugProposal", version)])
    assert loaded.other_tasks == []


def test_an_update_other_proposal_v1_reads_as_needing_no_task_open():
    # Recovery of a run 44 intent makes no "bug-closed" check it never had.
    loaded = payloads.load("UpdateOtherProposal", 1, UPDATE_OTHER_PROPOSAL_V1)
    assert loaded.open_task is None
    assert loaded.bug == 2138736


def test_an_update_other_proposal_v1_keeps_an_open_task_it_already_had():
    # Run 47 at 413ac9e stored open_task under v1, before 77393f8's bump.
    run_47 = UPDATE_OTHER_PROPOSAL_V1[:-1] + ',"open_task":"ubuntu/+source/python-invoke"}'
    loaded = payloads.load("UpdateOtherProposal", 1, run_47)
    assert loaded.open_task == "ubuntu/+source/python-invoke"


def test_an_open_task_is_a_source_package_target():
    with pytest.raises(ValidationError):
        UpdateOtherProposal(bug=1, open_task="python-invoke")


def test_file_bug_proposal_v1_reads_as_assigning_nobody():
    loaded = payloads.load("FileBugProposal", 1, FILE_BUG_PROPOSAL_V1)
    assert loaded.assignee is None
    assert loaded.subscribers == ["ubuntu-archive"]


def _facts(source="eclib", age=15.1):
    return package_facts(
        source,
        old_version="20250122-1",
        new_version="20250627-1",
        reasons=["cruft"],
        current_age=age,
    )


def test_every_old_payload_version_has_a_stored_example():
    old = {
        (name, version)
        for name, (_, current) in payloads.CURRENT.items()
        for version in range(1, current)
    }
    assert set(OLD_EXAMPLES) == old


@pytest.mark.parametrize("key", sorted(OLD_EXAMPLES))
def test_payload_upgrade_chain_loads_each_old_version(key):
    name, version = key
    loaded = payloads.load(name, version, OLD_EXAMPLES[key])
    cls, _ = payloads.CURRENT[name]
    assert type(loaded) is cls


def test_leftover_condition_v1_reads_from_version_as_both_versions():
    """Every v1 row ever written came from a source whose binary and source
    versions were equal, so the one value stands for both."""
    loaded = payloads.load("LeftoverCondition", 1, LEFTOVER_CONDITION_V1)
    assert loaded == LeftoverCondition(
        new_version="0.9.0+dfsg2-1",
        leftovers=[
            Leftover(
                binary="libifcopenshell0.8.1",
                source_version="0.8.1+dfsg1-10build1",
                binary_version="0.8.1+dfsg1-10build1",
                architectures=["amd64", "amd64v3", "arm64", "ppc64el", "s390x"],
            )
        ],
    )


def test_new_leftover_conditions_are_stored_as_v2():
    condition = LeftoverCondition(new_version="1", leftovers=[])
    _, name, version, _ = payloads.dump(condition)
    assert (name, version) == ("LeftoverCondition", 2)


def test_payload_with_an_unknown_key_is_refused_on_write():
    sneaky = _facts().model_copy(update={"rc_bugs": [1]})
    with pytest.raises(payloads.PayloadError, match="rc_bugs"):
        payloads.dump(sneaky)


def test_payload_with_an_unknown_key_in_a_nested_record_is_refused_on_write():
    leftover = Leftover(binary="b", source_version="1", binary_version="1", architectures=[])
    sneaky = LeftoverCondition(
        new_version="2", leftovers=[leftover.model_copy(update={"from_version": "1"})]
    )
    with pytest.raises(payloads.PayloadError, match="from_version"):
        payloads.dump(sneaky)


def test_payload_with_bytes_in_a_text_field_is_refused_on_write():
    sneaky = _facts().model_copy(update={"source": b"eclib"})
    with pytest.raises(payloads.PayloadError, match="source"):
        payloads.dump(sneaky)


def test_record_classes_refuse_unknown_keys_on_construction():
    with pytest.raises(ValidationError, match="rc_bugs"):
        PackageFacts.model_validate({**_facts().model_dump(), "rc_bugs": [1]})


def _models_in(cls, seen):
    if cls in seen:
        return
    seen.add(cls)
    for field in cls.model_fields.values():
        for arg in [field.annotation, *typing.get_args(field.annotation)]:
            for inner in [arg, *typing.get_args(arg)]:
                if isinstance(inner, type) and issubclass(inner, BaseModel):
                    _models_in(inner, seen)


@pytest.mark.parametrize("name", sorted(payloads.CURRENT))
def test_every_stored_payload_class_refuses_unknown_keys_and_coercion(name):
    seen = set()
    _models_in(payloads.CURRENT[name][0], seen)
    for cls in seen:
        assert cls.model_config.get("extra") == "forbid", cls
        assert cls.model_config.get("strict") is True, cls


def test_payload_with_a_wrong_type_is_refused_on_write():
    sneaky = PackageFacts.model_construct(**{**_facts().__dict__, "current_age": "old"})
    with pytest.raises(payloads.PayloadError):
        payloads.dump(sneaky)


def test_payload_of_an_unregistered_class_with_a_known_name_is_refused():
    class PackageFacts(Model):  # noqa: N801 - same name, different class
        source: str

    with pytest.raises(payloads.PayloadError, match="not a stored payload class"):
        payloads.dump(PackageFacts(source="x"))


def test_payload_newer_than_the_code_is_refused_on_read():
    with pytest.raises(payloads.PayloadError, match="newer than this code"):
        payloads.load("LeftoverCondition", 3, "{}")


def test_payload_that_fails_validation_after_upgrade_is_a_payload_error():
    with pytest.raises(payloads.PayloadError, match="LeftoverCondition v1"):
        payloads.load("LeftoverCondition", 1, '{"new_version":"1","leftovers":[],"x":1}')


def test_payload_hash_ignores_mapping_insertion_order():
    one = _facts().model_copy(update={"old_binaries": {"1": ["a"], "2": ["b"]}})
    two = _facts().model_copy(update={"old_binaries": {"2": ["b"], "1": ["a"]}})
    assert one == two
    assert payloads.dump(one) == payloads.dump(two)


def test_payload_hash_is_stable_and_depends_on_the_content():
    a = payloads.dump(_facts())[0]
    assert a == payloads.dump(_facts())[0]
    assert a != payloads.dump(_facts(age=16.0))[0]


# Through the store


def _insert_raw(state_dir, digest, name, version, payload):
    conn = sqlite3.connect(str(state_dir / DB_NAME))
    with conn:
        conn.execute(
            "INSERT INTO snapshot (hash, class_name, schema_version, payload) VALUES (?,?,?,?)",
            (digest, name, version, payload),
        )
    conn.close()


def test_store_reads_an_old_payload_upgraded_and_keeps_the_original(tmp_path):
    Store.open(str(tmp_path)).close()
    _insert_raw(tmp_path, "h1", "LeftoverCondition", 1, LEFTOVER_CONDITION_V1)
    store = Store.open(str(tmp_path))

    upgraded = store.snapshot("h1")
    assert isinstance(upgraded, LeftoverCondition)
    assert upgraded.leftovers[0].binary_version == "0.8.1+dfsg1-10build1"
    assert store.raw_snapshot("h1") == ("LeftoverCondition", 1, LEFTOVER_CONDITION_V1)


def test_stored_payloads_cannot_be_rewritten_or_deleted(tmp_path):
    Store.open(str(tmp_path)).close()
    _insert_raw(tmp_path, "h1", "LeftoverCondition", 1, LEFTOVER_CONDITION_V1)
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    with pytest.raises(sqlite3.IntegrityError, match="never rewritten"):
        conn.execute("UPDATE snapshot SET payload = '{}'")
    with pytest.raises(sqlite3.IntegrityError, match="never rewritten"):
        conn.execute("DELETE FROM snapshot")
    conn.close()


def test_a_replacing_insert_keeps_the_stored_snapshot(tmp_path):
    Store.open(str(tmp_path)).close()
    _insert_raw(tmp_path, "h1", "LeftoverCondition", 1, LEFTOVER_CONDITION_V1)
    conn = sqlite3.connect(str(tmp_path / DB_NAME))
    with conn:
        conn.execute("INSERT OR REPLACE INTO snapshot VALUES ('h1', 'LeftoverCondition', 2, '{}')")
    conn.close()
    assert Store.open(str(tmp_path)).raw_snapshot("h1") == (
        "LeftoverCondition",
        1,
        LEFTOVER_CONDITION_V1,
    )


def test_a_rowid_replacement_cannot_change_a_referenced_snapshot(tmp_path):
    from pmtriage import run as run_mod  # noqa: F401 - imports every payload class

    store = Store.open(str(tmp_path))
    run_id = store.start_run(
        started_at=datetime.datetime(2026, 11, 18, tzinfo=datetime.timezone.utc),
        mode="dry-run",
        excuses_generated=datetime.datetime(2026, 11, 18),
        devel_series="tenacious",
        pipeline_commit="abc",
        config_hash="h",
        partial=False,
    )
    store.add_package_evaluation(run_id, "eclib", "20250627-1", _facts())
    digest, name, version, original = payloads.dump(_facts())
    store.close()

    # Whatever the client's foreign-key setting (the sqlite3 shell's default
    # is off), aiming a replacement at the row's rowid must not change it.
    for fk in ("ON", "OFF"):
        conn = sqlite3.connect(str(tmp_path / DB_NAME), isolation_level=None)
        conn.execute(f"PRAGMA foreign_keys={fk}")
        rowid = None
        try:
            rowid = conn.execute(
                "SELECT rowid FROM snapshot WHERE hash = ?", (digest,)
            ).fetchone()[0]
            conn.execute(
                "INSERT OR REPLACE INTO snapshot (rowid, hash, class_name, schema_version, "
                "payload) VALUES (?, 'other', 'PackageFacts', 1, '{}')",
                (rowid,),
            )
        except sqlite3.Error:
            pass  # refused, or the table has no rowid to aim at
        conn.close()
    assert Store.open(str(tmp_path)).raw_snapshot(digest) == (name, version, original)


def test_unknown_snapshot_hash_is_a_store_error(tmp_path):
    store = Store.open(str(tmp_path))
    with pytest.raises(StoreError, match="no snapshot"):
        store.snapshot("missing")


@pytest.mark.parametrize(
    "name, version, payload",
    [
        ("LeftoverCondition", 2, "{not json"),
        ("LeftoverCondition", 1, '{"new_version":"1","leftovers":[{"binary":"b"}]}'),
        ("LeftoverCondition", 1, '{"new_version":"1","leftovers":"oops"}'),
        ("LeftoverCondition", 1, "[]"),
    ],
)
def test_a_malformed_stored_payload_is_a_payload_error(name, version, payload):
    with pytest.raises(payloads.PayloadError):
        payloads.load(name, version, payload)


def test_a_snapshot_that_fails_to_replay_names_its_hash_class_and_version(tmp_path):
    Store.open(str(tmp_path)).close()
    _insert_raw(tmp_path, "badhash", "LeftoverCondition", 1, "{not json")
    with pytest.raises(StoreError, match=r"snapshot badhash \(LeftoverCondition v1\)"):
        Store.open(str(tmp_path)).snapshot("badhash")


@pytest.mark.parametrize("age", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_number_is_refused(age):
    with pytest.raises(ValidationError):
        _facts(age=age)
    sneaky = _facts().model_copy(update={"current_age": age})
    with pytest.raises(payloads.PayloadError):
        payloads.dump(sneaky)


def test_a_tuple_held_where_a_list_is_declared_is_refused_on_write():
    sneaky = LeftoverCondition(new_version="1", leftovers=[]).model_copy(update={"leftovers": ()})
    with pytest.raises(payloads.PayloadError, match="leftovers"):
        payloads.dump(sneaky)


def test_a_stored_v1_fact_with_a_non_finite_age_fails_replay_clearly():
    """No such row exists: a probe on 2026-11-18 found all 10,350 snapshots
    of the dev store valid JSON, which a bare NaN or Infinity is not. So no
    replay rule maps them; reading one is a clear error, never a crash."""
    payload = _facts().model_dump_json().replace('"current_age":15.1', '"current_age":Infinity')
    assert "Infinity" in payload
    with pytest.raises(payloads.PayloadError, match="PackageFacts v1"):
        payloads.load("PackageFacts", 1, payload)


def test_bug_coverage_input_v1_reads_with_the_package_from_each_task_target():
    loaded = payloads.load("BugCoverageInput", 1, BUG_COVERAGE_INPUT_V1)
    assert [(t.package, t.series) for t in loaded.bug.tasks] == [
        ("eclib", None),
        ("eclib", "tenacious"),
        (None, None),
        (None, None),
    ]


def test_coverage_v1_reads_with_no_closed_linked_bugs():
    assert payloads.load("Coverage", 1, COVERAGE_V1).linked_closed == []


def test_bug_coverage_input_v2_reads_as_asked_without_a_subject():
    loaded = payloads.load("BugCoverageInput", 2, BUG_COVERAGE_INPUT_V2)
    assert loaded.problem.subject is None
    assert loaded.problem.case == "mir-requirement"
