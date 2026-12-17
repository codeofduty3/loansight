from conftest import link_ids, open_app
from fake_api import QUEUE_SIZE, loan_id

PAGE = "app_pages/review_queues.py"


def queue_ids(at):
    return link_ids(at.dataframe[0].value)


def test_queue_shows_the_tiers_next_loans(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert at.radio(key="rq_tier").value == 1
    assert queue_ids(at) == [loan_id(1, n) for n in range(1, QUEUE_SIZE + 1)]
    assert at.metric[0].value == "6"  # left to review in the tier
    assert "Ordered by the rule: most months behind first" in [c.value for c in at.caption]


def statuses(at):
    return dict(zip(queue_ids(at), at.dataframe[0].value["Status"], strict=True))


def test_a_decision_moves_on_and_keeps_the_loan_in_the_table(fake):
    at = open_app(fake, page=PAGE)
    first = loan_id(1, 1)
    at.button(key=f"rq_2026-06_{first}_confirm").click().run()
    assert not at.exception
    assert fake.last("review") == {
        "loan_id": first,
        "release": "2026-06",
        "decision": "confirm",
        "analyst": "analyst@example.com",
        "reason": None,
    }
    # The next loan comes up; the reviewed one stays in the table, greyed, with its status.
    assert at.main.selectbox[0].value == loan_id(1, 2)
    assert at.toast[0].value == f"Confirmed loan {first}."
    assert statuses(at) == {
        first: "✓ Confirmed",
        loan_id(1, 2): "Waiting",
        loan_id(1, 3): "Waiting",
        loan_id(1, 4): "Waiting",
    }
    assert at.metric[0].value == "5"  # left to review drops before "Clear reviewed"
    progress = at.main.get("progress")[0].proto.text
    assert "1 of 6 reviewed" in progress
    assert "1 by you this session" in progress

    # Picking a reviewed row shows its decision.
    at.main.selectbox[0].set_value(first).run()
    assert at.success[0].value.startswith("Confirmed by you at 15:00 UTC")


def test_clear_reviewed_takes_them_all_out_in_one_click(fake):
    at = open_app(fake, page=PAGE)
    at.button(key=f"rq_2026-06_{loan_id(1, 1)}_confirm").click().run()
    at.button(key=f"rq_2026-06_{loan_id(1, 2)}_confirm").click().run()
    assert at.main.selectbox[0].value == loan_id(1, 3)
    assert len(queue_ids(at)) == 5  # 3 waiting + 2 reviewed
    at.button(key="rq_clear_2026-06_1").click().run()
    assert not at.exception
    assert queue_ids(at) == [loan_id(1, 3), loan_id(1, 4), loan_id(1, 5)]
    assert set(statuses(at).values()) == {"Waiting"}
    assert at.button(key="rq_clear_2026-06_1").disabled
    assert "2 by you this session" in at.main.get("progress")[0].proto.text


def dismiss(at, key):
    """Click Dismiss…, then Dismiss in the dialog that asks first."""
    at.button(key=f"{key}_dismiss").click().run()
    assert not at.exception
    at.button(key=f"{key}_dismiss_yes").click().run()
    assert not at.exception


def test_dismiss_asks_first_and_needs_no_note(fake):
    at = open_app(fake, page=PAGE)
    key = f"rq_2026-06_{loan_id(1, 1)}"
    at.button(key=f"{key}_dismiss").click().run()
    assert not at.exception
    assert not fake.reviews_made  # the dialog asks first
    assert "No note" in at.caption[-1].value or any("No note" in c.value for c in at.caption)

    at.button(key=f"{key}_dismiss_no").click().run()  # Cancel
    assert not fake.reviews_made

    dismiss(at, key)
    assert fake.last("review")["decision"] == "dismiss"
    assert fake.last("review")["reason"] is None
    assert statuses(at)[loan_id(1, 1)] == "✗ Dismissed"
    assert at.metric[2].value == "1"


def test_a_note_is_optional_on_either_decision(fake):
    at = open_app(fake, page=PAGE)
    first, second = loan_id(1, 1), loan_id(1, 2)
    at.text_area(key=f"rq_2026-06_{first}_note").set_value("Servicer confirms hardship plan")
    at.button(key=f"rq_2026-06_{first}_confirm").click().run()
    assert fake.last("review")["reason"] == "Servicer confirms hardship plan"

    at.text_area(key=f"rq_2026-06_{second}_note").set_value("Paid in full last week")
    dismiss(at, f"rq_2026-06_{second}")
    assert fake.last("review")["reason"] == "Paid in full last week"
    at.main.selectbox[0].set_value(second).run()
    assert "Note: Paid in full last week" in at.warning[0].value


def test_change_decision(fake):
    at = open_app(fake, page=PAGE)
    first = loan_id(1, 1)
    at.button(key=f"rq_2026-06_{first}_confirm").click().run()
    at.main.selectbox[0].set_value(first).run()  # back to the reviewed loan
    at.button(key=f"rq_change_2026-06_{first}").click().run()
    assert not at.exception
    dismiss(at, f"rq_2026-06_{first}")
    assert fake.last("review")["decision"] == "dismiss"
    assert statuses(at)[first] == "✗ Dismissed"
    assert at.main.selectbox[0].value == first  # a changed decision stays to show the new result


def test_each_tier_has_its_own_queue(fake):
    at = open_app(fake, page=PAGE)
    at.radio(key="rq_tier").set_value(2).run()
    assert not at.exception
    assert queue_ids(at)[0] == loan_id(2, 1)
    assert fake.last("review_queue") == {"release": "2026-06", "tier": 2, "servicer": None}
    assert "Ordered by the model: highest probability of default first" in [c.value for c in at.caption]


def test_the_queue_is_not_drawn_before_a_reviewer_is_picked(fake):
    # The reviewer gate stops the run first, so no review button can be reached without a name.
    at = open_app(fake, page=PAGE, user={})
    assert not at.exception
    assert not [b for b in at.button if b.key and b.key.startswith("rq_")]


def table_row(at):
    return at.session_state["rq_table_2026-06_1"]["selection"]["cells"][0][0]


def test_the_tables_highlight_follows_the_loan_on_the_left(fake):
    # AppTest can't click a table cell, so this checks the other half: the table's selection is set
    # to the picked loan's row, whether it came from the list or came up after a decision.
    at = open_app(fake, page=PAGE)
    assert table_row(at) == 0
    at.main.selectbox[0].set_value(loan_id(1, 3)).run()
    assert not at.exception
    assert table_row(at) == 2
    at.button(key=f"rq_2026-06_{loan_id(1, 3)}_confirm").click().run()
    assert at.main.selectbox[0].value == loan_id(1, 4)
    assert table_row(at) == 3
