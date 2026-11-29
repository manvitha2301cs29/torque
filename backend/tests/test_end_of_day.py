"""End of day must work with mechanics who were added after the built-in demo team."""
from torque.engine import Engine


def test_end_of_day_with_an_added_mechanic():
    e = Engine(extra_techs=[{"tech": "amit", "name": "Amit", "skills": ["engine", "brakes", "general", "road_test"]}])
    e.advance(600)
    assert any(d["tech"] == "amit" for d in e.feedback["durations"]), "the scenario should give Amit some work"
    # make Amit clearly slower than assumed, so a speed update is proposed and has to be validated
    for d in e.feedback["durations"]:
        if d["tech"] == "amit":
            d["actual"] = d["base"] * 2
    result = e.feedback_router.run(validate_days=1)
    assert result["validated"] and e.day_closed
    assert any("Amit" in row["update"] for row in result["report"])
