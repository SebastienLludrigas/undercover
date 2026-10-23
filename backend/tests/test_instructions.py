def test_instructions_then_policy_wording(client):
    text = client.get("/api/instructions").json()["instructions"]
    assert text.startswith("# The UnderCover Agent")
    wording = text.index("# UnderCover Travel Insurance: Policy Wording")
    assert text.index("## How to work a claim") < wording
    assert "## 10. How we work out your payment" in text[wording:]
