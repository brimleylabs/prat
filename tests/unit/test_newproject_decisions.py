from prat.newproject import decision_criteria, decisions_text


def test_approved_open_questions_become_requirements() -> None:
    plan = {
        "open_questions": [
            {"question": "Track spacing?", "assumption": "an optional spacing field per crop"},
            {"question": "Unanswered?", "assumption": ""},
        ]
    }
    text = decisions_text(plan)
    assert "Decided when the plan was approved" in text
    assert "Track spacing? Decided: an optional spacing field per crop" in text
    assert decision_criteria(plan) == [
        "Approved decision built: an optional spacing field per crop"
    ]
    assert decisions_text({}) == "" and decision_criteria({}) == []
