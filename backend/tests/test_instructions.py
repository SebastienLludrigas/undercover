def test_instructions_for_the_queue_and_a_claim(client):
    instructions = client.get("/api/instructions").json()
    assert set(instructions) == {"queue", "claim"}
    assert "`work_claim`" in instructions["queue"]
    assert "`list_sections`" in instructions["claim"]
    assert "`read_section`" in instructions["claim"]


def test_instructions_leave_out_the_policy_wording(client):
    for text in client.get("/api/instructions").json().values():
        assert "## 10. How we work out your payment" not in text
