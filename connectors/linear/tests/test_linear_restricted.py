from linear_fakes import comment, connect, issue, linear, operations, team

PRIVATE = [team("ENG"), team("OPS", "private"), team("SUB", "restricted")]


def private_source():
    return linear(
        [
            issue(1),
            issue(2, key="OPS", visibility="private"),
            issue(3, key="SUB", visibility="restricted"),
        ],
        [
            comment(1, on=1),
            comment(2, on=2, key="OPS", visibility="private"),
        ],
        teams=PRIVATE,
    )


def audit(result) -> list[tuple[str, str, bool]]:
    rows = [("upsert", item.external_id, item.restricted) for item in result.upserts]
    rows += [("delete", external_id, False) for external_id in result.deletes]
    return sorted(rows)


async def test_private_teams_are_not_read_by_default():
    source = private_source()
    result = await connect(source, teams=["ENG", "OPS", "SUB"]).pull()
    assert audit(result) == [
        ("upsert", "comment-comment-1", False),
        ("upsert", "issue-eng-1", False),
    ]
    # The private teams are not even asked about: nothing of them reaches the sync.
    keys = {v["filter"]["team"]["key"]["eq"] for v in operations(source, "Issues")}
    assert keys == {"ENG"}
    assert result.cursor["teams"]["OPS"] == {"mode": "skip"}
    assert result.cursor["teams"]["SUB"] == {"mode": "skip"}


async def test_private_teams_can_be_imported_with_the_mark():
    result = await connect(
        private_source(), teams=["ENG", "OPS", "SUB"], restricted_content="import"
    ).pull()
    assert audit(result) == [
        ("upsert", "comment-comment-1", False),
        ("upsert", "comment-comment-2", True),
        ("upsert", "issue-eng-1", False),
        ("upsert", "issue-ops-2", True),
        ("upsert", "issue-sub-3", True),
    ]
    assert result.cursor["teams"]["OPS"]["mode"] == "import"


async def test_a_team_that_turns_private_is_emptied():
    # It was imported as public: its issues must go, whatever the cursor says.
    source = linear(
        [issue(1, key="OPS", visibility="private"), issue(2, key="OPS", visibility="private")],
        teams=[team("OPS", "private")],
    )
    cursor = {"teams": {"OPS": {"mode": "open", "issues": {"since": "2026-02-01T00:00:00.000Z"}}}}
    result = await connect(source, teams=["OPS"]).pull(cursor)
    assert sorted(result.deletes) == ["issue-ops-1", "issue-ops-2"]
    assert result.upserts == []
    assert result.cursor == {"teams": {"OPS": {"mode": "skip"}}}
    ids = operations(source, "IssueIds")
    assert ids[0]["filter"] == {"team": {"key": {"eq": "OPS"}}}


async def test_the_purge_reads_every_page_of_issue_ids():
    issues = [issue(n, key="OPS", visibility="private") for n in range(1, 6)]
    source = linear(issues, teams=[team("OPS", "private")], page_size=2)
    cursor = {"teams": {"OPS": {"mode": "import", "issues": {"since": "2026-02-01T00:00:00.000Z"}}}}
    result = await connect(source, teams=["OPS"]).pull(cursor)
    assert len(result.deletes) == 5
    assert [v["after"] for v in operations(source, "IssueIds")] == [None, "o2", "o4"]


async def test_a_team_that_turns_public_is_read_again_from_the_start():
    source = linear(
        [issue(1, "2026-01-01T10:00:00.000Z")], [comment(1, updated="2026-01-02T10:00:00.000Z")]
    )
    cursor = {
        "teams": {
            "ENG": {
                "mode": "skip",
                "issues": {"since": "2026-02-01T00:00:00.000Z"},
                "comments": {"since": "2026-02-01T00:00:00.000Z"},
            }
        }
    }
    result = await connect(source).pull(cursor)
    # Older than the position of the previous run, but never read: the position is dropped.
    assert [item.external_id for item in result.upserts] == ["issue-eng-1", "comment-comment-1"]
    assert "updatedAt" not in operations(source, "Issues")[0]["filter"]
    assert result.cursor["teams"]["ENG"]["mode"] == "open"


async def test_changing_the_setting_rereads_the_private_teams_with_the_new_mark():
    source = private_source()
    cursor = {"teams": {"OPS": {"mode": "import", "issues": {"since": "2026-03-01T00:00:00.000Z"}}}}
    skipped = await connect(source, teams=["OPS"]).pull(cursor)
    assert skipped.deletes == ["issue-ops-2"]

    before = {"teams": {"OPS": {"mode": "skip"}}}
    imported = await connect(source, teams=["OPS"], restricted_content="import").pull(before)
    assert audit(imported) == [
        ("upsert", "comment-comment-2", True),
        ("upsert", "issue-ops-2", True),
    ]


async def test_a_team_that_keeps_its_mode_keeps_its_position():
    source = linear([], [], teams=PRIVATE)
    cursor = {
        "teams": {
            "OPS": {
                "mode": "import",
                "issues": {"since": "2026-02-01T00:00:00.000Z"},
                "comments": {"since": "2026-02-01T00:00:00.000Z"},
            }
        }
    }
    result = await connect(source, teams=["OPS"], restricted_content="import").pull(cursor)
    assert result.cursor == cursor
    assert operations(source, "Issues")[0]["filter"]["updatedAt"] == {
        "gte": "2026-02-01T00:00:00.000Z"
    }


async def test_an_issue_that_moved_to_a_private_team_is_removed_in_the_sync_that_sees_it():
    # An open team's stream can still return an issue whose team says otherwise.
    moved = issue(1, key="ENG", visibility="private")
    source = linear([moved], [comment(1, visibility="private")])
    result = await connect(source).pull()
    assert audit(result) == [
        ("delete", "comment-comment-1", False),
        ("delete", "issue-eng-1", False),
    ]
