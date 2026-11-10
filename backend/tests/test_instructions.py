def test_instructions_for_working_a_claim(client):
    instructions = client.get("/api/instructions").json()
    assert set(instructions) == {"claim"}
    assert "`list_sections`" in instructions["claim"]
    assert "`read_section`" in instructions["claim"]


def test_instructions_leave_out_the_policy_wording(client):
    for text in client.get("/api/instructions").json().values():
        assert "## 10. How we work out your payment" not in text
